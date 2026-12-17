"""Read a work list from one run. Retain full evidence outside model context."""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from datetime import datetime, timezone
from http.client import HTTPException
from typing import Any

from . import measurements, sheet_measurements, stage_view, task_contracts
from .client import EdaAiClient, EdaAiError
from .facts import verify_facts
from .inspections import (
    FLOW_STAGES,
    StageSession,
    _path_fields,
    _native_plan,
    compile_inspection,
)
from .reports import checklist_report, match_report

_FORMAT = "eda.stage-sheet.v1"
_UNAVAILABLE = (EdaAiError, OSError, HTTPException, ValueError)
_MALFORMED = _UNAVAILABLE + (KeyError, TypeError, AttributeError, IndexError)
_CONTEXT = ("run_id", "design_id", "revision_id")


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate JSON key")
    return values


def _load(raw):
    data = json.loads(raw, object_pairs_hook=_unique)
    json.dumps(data, allow_nan=False)
    return data


def _requests(questions, certified):
    if questions is not None:
        if not isinstance(questions, list):
            raise ValueError("expected a list of questions")
        items = [dict(id=str(i), question=q) for i, q in enumerate(questions, 1)]
    else:
        items = deepcopy(certified)
    if not isinstance(items, list) or not items:
        raise ValueError("expected a nonempty work list")
    seen = set()
    for item in items:
        if (
            not isinstance(item, dict)
            or any(
                not isinstance(item.get(k), str) or not item[k].strip()
                for k in ("id", "question")
            )
            or item["id"] in seen
            or (
                certified is not None
                and (
                    set(item) != {"id", "question", "answer_schema"}
                    or not isinstance(item["answer_schema"], dict)
                )
            )
        ):
            raise ValueError("expected complete questions and distinct report IDs")
        seen.add(item["id"])
    json.dumps(items, allow_nan=False)
    return items


def _stage_labels(stages):
    if (
        not isinstance(stages, list)
        or not stages
        or any(
            not isinstance(s, str) or not re.fullmatch("[a-zA-Z][a-zA-Z0-9_]*", s)
            for s in stages
        )
        or len(set(stages)) != len(stages)
    ):
        raise ValueError("expected ordered distinct stages")
    return {s: s for s in stages}


def _context(certified):
    """Only a trusted checklist may declare flow roles or max/min semantics."""
    if not isinstance(certified, dict):
        return certified, {s: s for s in FLOW_STAGES}, None, None
    stages = _stage_labels(certified.get("stages"))
    current = certified.get("current")
    check = certified.get("path_check")
    if (
        set(certified)
        - {"stages", "current", "path_check", "reports", "exact_paths", "vary_regions"}
        or certified.get("exact_paths", "stored") not in ("stored", "fresh")
        or (certified.get("exact_paths") == "fresh" and check is None)
        or type(certified.get("vary_regions", False)) is not bool
        or not isinstance(certified.get("reports"), list)
        or ("current" in certified and current not in stages)
        or ("path_check" in certified and check not in ("setup", "hold"))
    ):
        raise ValueError(
            "expected ordered distinct stages, bound current stage and a single path check"
        )
    return certified["reports"], stages, current, check


def _plan(item, labels, current, check, scoped):
    question = item["question"]
    schema = item.get("answer_schema")
    if schema is None and len(question) <= 4096:
        fresh = re.fullmatch(
            r"(?:请)?(?:重算|重新计算) *(.+)|(?:please )?(?:recompute|rerun) (.+)",
            question,
            re.I | re.ASCII,
        )
        if fresh:
            exact = _path_fields(fresh[1] or fresh[2], labels)
            if not exact:
                return None
            item["answer_schema"] = exact[1]
            return dict(exact[0], task="fresh_path")
    if schema is None and (exact := _path_fields(question, labels)):
        item["answer_schema"] = exact[1]
        return exact[0]
    calculation = _native_plan(
        question, labels, current, schema, None, report=schema is not None
    )
    if calculation:
        return calculation
    if schema is None:
        return compile_inspection(question, labels)
    return checklist_report(
        question, labels, schema, current=current, path_check=check, scoped=scoped
    )


def _section_requests(questions, certified):
    """Bind only explicit, complete stored reports. No approval for new analyses."""
    design = certified.get("text_design")
    labels = _stage_labels(certified.get("stages"))
    keys = {"stages", "text_design", "stage_sections"}
    current, baseline = certified.get("current"), certified.get("baseline")
    if "stage_measures" in certified:
        keys.update(("stage_measures", "current", "baseline"))
    if (
        set(certified) - keys
        or not isinstance(design, str)
        or not design.strip()
        or (
            "current" in certified
            and (not isinstance(current, str) or current not in labels)
        )
        or (
            "baseline" in certified
            and (
                not current
                or not isinstance(baseline, str)
                or baseline not in labels
                or baseline == current
            )
        )
    ):
        raise ValueError("expected design, stages and distinct bound measurement roles")
    for key, names in (
        ("stage_sections", stage_view.SECTIONS),
        ("stage_measures", measurements.FIELDS),
    ):
        if key not in certified:
            continue
        values = certified[key]
        if (
            not isinstance(values, list)
            or not values
            or not all(isinstance(x, str) and x in names for x in values)
            or len(values) != len(set(values))
        ):
            raise ValueError("expected distinct allowed " + key)
    allowed = certified.get("stage_sections", ())
    measures = certified.get("stage_measures", ())
    items = _requests(questions, None)
    plans = []
    for item in items:
        q = item["question"]
        item["request"] = dict(design=design, question=q)
        valid = len(q) <= 1024 and q.isprintable()
        plan = stage_view.scoped(q, labels, None) if valid and allowed else None
        if valid and measures and not plan:
            plan = sheet_measurements.compile_plan(q, labels, current, baseline)
            if plan:
                if not measurements.measure_fields(plan["measures"]).issubset(measures):
                    item["unmatched"] = ["measurement fields"]
                    plans.append(None)
                    continue
                item.update(
                    template="measure",
                    measures=plan["measures"],
                    answer_schema=sheet_measurements.schema(plan),
                )
                plans.append(plan)
                continue
        if (
            not plan
            or plan["task"] != "stage_facts"
            or not set(plan["sections"].split(",")).issubset(allowed)
        ):
            item["unmatched"] = [
                "stage report or measurement" if measures else "stage report"
            ]
            plans.append(None)
            continue
        item.update(
            template="stage_facts",
            stage=plan["snapshot"],
            sections=plan["sections"],
            answer_schema=stage_view.section_schema(plan["sections"]),
        )
        plans.append(plan)
    return items, plans


def _proposals(questions, certified):
    if isinstance(certified, dict) and {
        "stage_sections",
        "stage_measures",
    }.intersection(certified):
        return _section_requests(questions, certified)
    questions, certified, typed = task_contracts.prepare(questions, certified)
    scoped = isinstance(certified, dict)
    reports, labels, current, check = _context(certified)
    if questions is None or certified is None:
        items = _requests(questions, reports)
        return items, [_plan(item, labels, current, check, scoped) for item in items]
    items = _requests(questions, None)
    templates = [
        (
            row["question"],
            row["answer_schema"],
            _plan(row, labels, current, check, scoped),
        )
        for row in _requests(None, reports)
    ]
    plans = []
    for i, item in enumerate(items):
        match = match_report(
            item["question"],
            labels,
            templates,
            current=current,
            path_check=check,
            scoped=scoped,
            vary_regions=scoped and certified.get("vary_regions", False),
        )
        if typed is not None:
            requests, approved = typed
            if not task_contracts.bind(item, requests[i], approved, match):
                match = None
        elif match:
            item["answer_schema"] = match[0]
        plans.append(match[1] if match else None)
    return items, plans


def _compile(questions, certified):
    items, plans = _proposals(questions, certified)
    if isinstance(certified, dict) and certified.get("exact_paths") == "fresh":
        for index, plan in enumerate(plans):
            if not plan:
                continue
            if plan.get("task") == "path_trace":
                plans[index] = dict(plan, task="fresh_path")
            elif (
                plan.get("task") != "fresh_path"
                and "startpoint" in plan
                and "endpoint" in plan
            ):
                # Those stored projections cannot prove a new exact-path run.
                plans[index] = None
    return items, plans


def compile_checklist(
    reviewed: list[dict[str, Any]],
    *,
    stages: list[str],
    current: str | None = None,
    path_check: str | None = None,
    exact_paths: str = "stored",
    vary_regions: bool = False,
    text_design: str | None = None,
) -> dict[str, Any]:
    """Pack host-reviewed examples offline, without granting approval to user input.

    Every example must produce the same unique plan when bound individually
    and through the final checklist. Never resolve conflicting rules by order.
    With text_design, bare questions may inherit a uniquely matched example's
    delivery rules for that registered design only.
    """
    if not isinstance(reviewed, list) or not reviewed:
        raise ValueError("expected a nonempty list of reviewed tasks")
    config = dict(
        stages=deepcopy(stages),
        exact_paths=exact_paths,
        vary_regions=vary_regions,
        tasks=[],
    )
    if current is not None:
        config["current"] = current
    if path_check is not None:
        config["path_check"] = path_check

    def resolve(task, checklist):
        (item,), (plan,) = _compile(task, checklist)
        return plan, item.get("answer_schema")

    expected = []
    for index, task in enumerate(reviewed, 1):
        if not isinstance(task, dict):
            raise ValueError(f"expected a reviewed task object at {index}")
        try:
            single = resolve(task, dict(config, tasks=[task]))
        except ValueError as exc:
            raise ValueError(f"reviewed task {index}: {exc}") from exc
        if not single[0]:
            raise ValueError(f"unsupported reviewed task {index}")
        expected.append(single)
        if not config["tasks"] or resolve(task, config) != single:
            config["tasks"].append(deepcopy(task))
    for index, task in enumerate(reviewed, 1):
        if resolve(task, config) != expected[index - 1]:
            raise ValueError(f"ambiguous or conflicting checklist at task {index}")
    if text_design is not None:
        if not isinstance(text_design, str) or not text_design.strip():
            raise ValueError("expected a host-bound text design")
        config["text_design"] = text_design
    return config


def _stages(plan):
    return [plan[key] for key in ("snapshot", "via", "to", "stage") if key in plan]


def _saved_path(prior):
    """Only a complete, single-observation file can supply an implicit path."""
    from .stored_path import StoredPath

    summary = prior.get("summary")
    if (
        len(prior["proofs"]) != 1
        or not isinstance(summary, dict)
        or summary.get("status") != "available"
        or summary.get("pending") != []
    ):
        return None
    ((receipt, packet),) = prior["proofs"].items()
    try:
        q = packet["data"]["selectors"]
        if not isinstance(q, dict):
            raise ValueError("invalid saved path selectors")
    except (TypeError, KeyError) as exc:
        raise ValueError("invalid saved path proof") from exc
    if q.get("task") != "path_trace" or any(
        k in q for k in ("timing", "via_timing", "to_timing")
    ):
        return None
    view = StoredPath(packet, receipt=receipt)
    if not view.stages or set(view.stages) != set(prior["scopes"]):
        return None
    keys = ("snapshot", "via", "to") if len(view.stages) == 3 else ("snapshot", "to")
    return dict(
        zip(keys, view.stages),
        task="path_trace",
        **{k: q[k] for k in ("startpoint", "endpoint", "check")},
    )


def _followups(items, plans, prior):
    """A single explicit anchor followed only by same-path questions, or offline."""
    from .path_questions import compile_path_question
    from .path_view import field_schema, sections_for

    prefixes = [
        re.fullmatch(
            r"(?:同一路径|same path) *[，,:：] *(.+)", item["question"], re.I | re.ASCII
        )
        if len(item["question"]) <= 4096
        else None
        for item in items
    ]
    if not any(prefixes):
        return
    if all(prefixes) and prior:
        anchor = _saved_path(prior)
    elif not prefixes[0] and all(prefixes[1:]) and "answer_schema" in items[0]:
        anchor = plans[0]
    else:
        return
    if not anchor or anchor.get("task") not in ("path_trace", "fresh_path"):
        return
    count = len(_stages(anchor))
    for i, prefix in enumerate(prefixes):
        if prefix and (fields := compile_path_question(prefix[1], count=count)):
            schema = field_schema(fields, count)
            items[i]["answer_schema"] = schema
            plans[i] = dict(anchor, sections=sections_for(schema, count))


def _bind(client, run_id, labels, saved, offline):
    scopes = {}
    for stage in labels:
        if offline:
            if stage in saved:
                scopes[stage] = saved[stage]
            continue
        try:
            one = StageSession.from_run(client, run_id, [stage])
        except _UNAVAILABLE:
            continue
        scope = one.pinned_scopes()[0]
        if stage in saved and saved[stage] != scope:
            raise ValueError("original flow snapshot changed since the saved read")
        scopes[stage] = scope
    all_scopes = {**saved, **scopes}
    for label, scope in all_scopes.items():
        if (
            not isinstance(scope, dict)
            or set(scope) != {*_CONTEXT, "stage", "snapshot_id"}
            or scope["stage"] != label
            or scope["run_id"] != run_id
            or not all(isinstance(v, str) and v.strip() for v in scope.values())
        ):
            raise ValueError("invalid saved scope")
    identities = {tuple(s[k] for k in _CONTEXT) for s in all_scopes.values()}
    if len(identities) > 1 or len(
        {s["snapshot_id"] for s in all_scopes.values()}
    ) != len(all_scopes):
        raise ValueError("conflicting stage identities in one run")
    return scopes


def _discover(client, scopes, endpoints):
    """Return exact parent + to_pin candidates. DF also checks native inputs."""
    matches = {key: [] for key in endpoints}
    first = next(iter(scopes.values()))
    reply = client.get_run_summary(first["run_id"])
    data = reply["data"]
    if (
        reply["contract_version"] != "0.2"
        or reply["tool"] != "get_run_summary"
        or reply["status"] != "available"
        or reply["missing"] != []
        or reply["scope"]["run_id"] != first["run_id"]
        or data["run_found"] is not True
        or any(data[k] != first[k] for k in _CONTEXT)
    ):
        raise EdaAiError("inconsistent run summary")
    for entry in data["snapshots"]:
        row = entry["snapshot"]
        context = row.get("run_summary", {}).get("timing_context") or {}
        filters = context.get("requested_filters") or {}
        key = (row["stage"], filters.get("to_pin"))
        if key not in matches or set(filters) != {"to_pin"}:
            continue
        parent = scopes[row["stage"]]
        if context.get("parent_snapshot_id") != parent["snapshot_id"]:
            continue
        sid = row["snapshot_id"]
        if (
            any(row[k] != parent[k] for k in _CONTEXT)
            or not isinstance(sid, str)
            or not sid.strip()
            or any(sid == s["snapshot_id"] for s in scopes.values())
        ):
            raise EdaAiError("inconsistent endpoint identity")
        matches[key].append(sid)
    return matches


def _supplements(client, scopes, plans, saved, offline):
    keys = {
        (p["snapshot"], p["endpoint"])
        for p in plans
        if p and p.get("task") == "directed" and p["snapshot"] in scopes
    }
    if not keys:
        return {}, {}
    if offline:
        candidates = {key: [] for key in keys}
        for s in saved:
            if (
                not isinstance(s, dict)
                or set(s) != {"stage", "endpoint", "snapshot_id"}
                or not all(isinstance(v, str) and v.strip() for v in s.values())
            ):
                raise ValueError("invalid saved supplement")
            key = (s["stage"], s["endpoint"])
            if key in keys:
                candidates[key].append(s["snapshot_id"])
    else:
        try:
            candidates = _discover(client, scopes, keys)
        except _MALFORMED:
            return {}, dict.fromkeys(keys, "cannot verify endpoint catalog")
    selected = {}
    problems = {}
    for key, ids in candidates.items():
        if len(ids) == 1:
            selected[key] = ids[0]
        elif ids:
            problems[key] = "ambiguous endpoint supplements"
    if len(set(selected.values())) != len(selected):
        return {}, dict.fromkeys(keys, "conflicting endpoint supplements")
    return selected, problems


def _key(sid, query):
    return sid, tuple(sorted(query.items()))


class _Reads(StageSession):
    """Reuse only a verified, identically scoped request. Reproject every answer."""

    def __init__(self, client, scopes, extra, prior, offline):
        super().__init__(
            client,
            {stage: s["snapshot_id"] for stage, s in scopes.items()},
            supplements={"endpoint:" + sid: sid for sid in extra.values()},
        )
        self._identities = {s["snapshot_id"]: s for s in scopes.values()}
        for (stage, _), sid in extra.items():
            self._identities[sid] = dict(scopes[stage], snapshot_id=sid)
        self.packets = {}
        self.cached = {}
        self.saved_paths = {}
        self.offline = offline
        self.reads = 0
        for receipt, packet in prior.items():
            try:
                data = packet["data"]
                verify_facts(
                    packet, data["snapshot_id"], data["selectors"], receipt=receipt
                )
                key = _key(data["snapshot_id"], data["selectors"])
            except (TypeError, KeyError, AttributeError) as err:
                raise ValueError("invalid saved packet") from err
            if offline or packet["status"] == "available":
                if key in self.cached:
                    raise ValueError("conflicting packets for the same request")
                self.cached[key] = packet
                query = dict(data["selectors"])
                if (
                    query.get("task") == "path_trace"
                    and packet["status"] == "available"
                ):
                    query.pop("sections", None)
                    base = _key(data["snapshot_id"], query)
                    self.saved_paths.setdefault(base, []).append(packet)

    def _cached(self, sid, query):
        key = _key(sid, query)
        if key in self.cached:
            return self.cached[key]
        if not query["task"].endswith("_links") or query.get("limit", "3") != "3":
            return None
        # Connectivity alone has this default. Reuse the unmodified packet only
        # if every contributing stage actually attests to that exact limit.
        other = dict(query)
        if "limit" in other:
            del other["limit"]
        else:
            other["limit"] = "3"
        packet = self.cached.get(_key(sid, other))
        if packet is None or packet["status"] != "available":
            return None
        for label, proof in packet["data"]["proof"].items():
            if label.startswith("links.") and (
                type(proof.get("limit")) is not int or proof["limit"] != 3
            ):
                return None
        return packet

    def call(self, arguments):
        _, sid, query = self._bind_call(arguments)
        packet = self._cached(sid, query)
        if packet is not None:
            result = self.replay(deepcopy(packet), receipt=packet["data"]["receipt"])
        elif self.offline:
            return dict(status="needs_evidence", reason="no exact saved read")
        else:
            self.reads += 1
            result = super().call(arguments)
            packet = self.proof(result["receipt"])
            self.cached[_key(sid, query)] = packet
        self.packets[result["receipt"]] = packet
        return result


def _section_answers(session, scopes, items, plans):
    """Share one proof per snapshot. A partial union must not hide available parts."""
    groups = {}
    for item, plan in zip(items, plans):
        if (
            item.get("template") == "stage_facts"
            and plan
            and plan["snapshot"] in scopes
        ):
            groups.setdefault(plan["snapshot"], []).append(item)
    results = {}
    for stage, group in groups.items():
        if len({it["sections"] for it in group}) < 2:
            continue
        fields = {k for it in group for k in it["answer_schema"]["properties"]}
        try:
            result = session.inspect(
                dict(
                    snapshot=stage,
                    task="stage_facts",
                    sections=stage_view.sections_for(fields),
                )
            )
            if result["status"] != "available":
                continue
            rows = {
                it["id"]: session.select_brief(
                    result["receipt"], schema=it["answer_schema"]
                )
                for it in group
            }
        except _MALFORMED:
            rows = {
                it["id"]: dict(
                    status="needs_investigation",
                    reason="grouped read or verification failed",
                )
                for it in group
            }
        results.update(rows)
    return results


def _paths(session, scopes, items, plans):
    """Bind the complete list first. Never combine different scopes or endpoints."""
    from .stored_path import StoredPath

    groups = {}
    for item, plan in zip(items, plans):
        if (
            not plan
            or plan.get("task") not in ("path_trace", "fresh_path")
            or "answer_schema" not in item
        ):
            continue
        stages = tuple(_stages(plan))
        if any(s not in scopes for s in stages):
            continue
        # Only vary the requested sections. Keep every other bound selector,
        # including the ordered snapshot IDs, in the lookup key.
        _, sid, query = session._bind_call(dict(plan, task="path_trace"))
        query.pop("sections", None)
        key = _key(sid, query)
        _, _, entries = groups.setdefault(key, (stages, query, {}))
        entries[item["id"]] = dict(schema=item["answer_schema"])
    results = {}
    for key, (stages, query, entries) in groups.items():
        for packet in session.saved_paths.get(key, ()):
            receipt = packet["data"]["receipt"]
            prior = StoredPath(packet, receipt=receipt)
            session.replay(packet, receipt=receipt)
            if prior.stages != stages:
                raise ValueError("saved path has different stages")
            for name, request in entries.items():
                row = prior.select(**request)
                if row["status"] == "available":
                    if name in results:
                        # Multiple saved sections can include the same timing.
                        # Keep the first proof only if the requested values agree.
                        other = results[name]["answer"]
                        if any(
                            other[k] != value
                            for k, value in row["answer"].items()
                            if k != "evidence_ids"
                        ):
                            raise ValueError("conflicting saved path observations")
                        continue
                    session.packets[receipt] = packet
                    results[name] = dict(row, task="path_trace", receipt=receipt)
        entries = {
            name: request for name, request in entries.items() if name not in results
        }
        if not entries:
            continue
        try:
            reader = session.path_reader(
                list(stages),
                startpoint=query["startpoint"],
                endpoint=query["endpoint"],
                check=query["check"],
            )
            batch = reader.reports(entries)
        except _MALFORMED:
            # A missing grouped read must not discard independently saved answers.
            # In particular, a failed verification is never a successful row.
            for name in entries:
                results[name] = (
                    dict(status="needs_evidence", reason="no saved path read")
                    if session.offline
                    else dict(
                        status="needs_investigation",
                        reason="path read or verification failed",
                    )
                )
            continue
        for name, row in batch["results"].items():
            results[name] = dict(row, task="path_trace", receipt=row["source_receipt"])
    return results


def _answer(session, scopes, plan, schema, extra, problems):
    if not plan:
        return dict(status="needs_investigation", reason="unrecognized request")
    if missing := [s for s in _stages(plan) if s not in scopes]:
        return dict(status="needs_scope", stages=missing)
    if "task" not in plan:
        return plan
    supplement = None
    if plan["task"] == "directed":
        key = (plan["snapshot"], plan["endpoint"])
        if key in problems:
            return dict(status="needs_investigation", reason=problems[key])
        if key in extra:
            supplement = "endpoint:" + extra[key]
        elif session.offline:
            return dict(status="needs_evidence", reason="no saved endpoint supplement")
    try:
        result = session.inspect(plan, schema=schema, supplement=supplement)
    except _MALFORMED:
        return dict(status="needs_investigation", reason="read or verification failed")
    if result["status"] != "available":
        result.pop("answer", None)
    return result


def _pending_trace(row, plan):
    """A fresh request can retain a preflight proof but never its stored answer."""
    fresh = plan.get("task") == "fresh_path"
    stages = _stages(plan)
    missing = row.get("missing", [])
    gaps = [s for s in stages if s + ".no_stored_match" in missing]
    if row["status"] == "partial":
        if not gaps or len(gaps) != len(missing) or "answer" in row:
            return row
    elif row["status"] != "available" or not fresh or missing:
        return row
    if fresh:
        row = dict(
            task="path_trace",
            check=plan["check"],
            status="needs_analysis",
            receipt=row["receipt"],
            source_receipt=row["source_receipt"],
        )
    return dict(
        row,
        operation="fresh-path" if fresh else "complete-path",
        analysis_stages=stages if fresh else gaps,
    )


def read_sheet(
    client: EdaAiClient,
    run_id: str,
    questions: list[str] | list[dict[str, Any]] | dict[str, Any] | None = None,
    *,
    certified: list[dict[str, Any]] | dict[str, Any] | None = None,
    saved: bytes | None = None,
    receipt: str | None = None,
    offline: bool = False,
) -> dict[str, Any]:
    """Answer stage questions from one run without submitting native jobs.

    Only the host may supply certified canonical reports. With new questions,
    reuse their contracts only after unique template matching. Without new
    questions, read the approved list itself. Pass saved bytes and an
    independently trusted SHA-256 to resume, or add offline to forbid all I/O
    to services. Deliver only available rows.
    """
    if not isinstance(run_id, str) or not run_id.strip() or type(offline) is not bool:
        raise ValueError("expected a run ID and a boolean offline flag")
    prior = {}
    if saved is not None:
        if not isinstance(saved, bytes) or hashlib.sha256(saved).hexdigest() != receipt:
            raise ValueError("expected a trusted sheet receipt")
        prior = _load(saved)
        if (
            not isinstance(prior, dict)
            or prior.get("format") != _FORMAT
            or prior.get("run_id") != run_id
            or not isinstance(prior.get("scopes"), dict)
            or not isinstance(prior.get("proofs"), dict)
            or not isinstance(prior.get("supplements"), list)
        ):
            raise ValueError("expected a saved sheet for this run")
    elif receipt is not None or offline:
        raise ValueError("supply saved sheet and trusted receipt together")
    items, plans = _compile(questions, certified)
    if certified is None:
        _followups(items, plans, prior if offline else None)
    labels = dict.fromkeys(s for plan in plans if plan for s in _stages(plan))
    scopes = _bind(client, run_id, labels, prior.get("scopes", {}), offline)
    typed = {}
    if "request" in items[0]:
        design = items[0]["request"]["design"]
        if any(scope["design_id"] != design for scope in scopes.values()):
            raise ValueError("registered run and requested design differ")
        typed["task_input"] = "single" if isinstance(questions, dict) else "batch"
    extra, problems = _supplements(
        client, scopes, plans, prior.get("supplements", []), offline
    )
    session = (
        _Reads(client, scopes, extra, prior.get("proofs", {}), offline)
        if scopes
        else None
    )
    grouped = _paths(session, scopes, items, plans)
    grouped.update(_section_answers(session, scopes, items, plans))
    if isinstance(certified, dict) and "stage_measures" in certified:
        grouped.update(
            sheet_measurements.answers(
                session,
                scopes,
                items,
                plans,
                certified["stage_measures"],
                _MALFORMED + (ArithmeticError,),
            )
        )
    results = {}
    pending = []
    for item, plan in zip(items, plans):
        row = grouped.get(item["id"])
        if row is None:
            row = _answer(
                session, scopes, plan, item.get("answer_schema"), extra, problems
            )
        elif row.get("task") == "path_trace":
            row = _pending_trace(row, plan)
        if "unmatched" in item:
            row["reason"] = "no matching approved " + ", ".join(item["unmatched"])
        results[item["id"]] = row
        if row["status"] != "available":
            pending.append(
                dict(
                    id=item["id"],
                    question=item["question"],
                    **{
                        k: row[k]
                        for k in (
                            "status",
                            "reason",
                            "stages",
                            "missing",
                            "analysis_stages",
                            "operation",
                        )
                        if row.get(k)
                    },
                )
            )
    origin = {}
    if (
        not offline
        and any(p.get("analysis_stages") for p in pending)
        and isinstance(getattr(client, "data_url", None), str)
    ):
        origin["path_origin"] = dict(
            service=hashlib.sha256(client.data_url.encode()).hexdigest(),
            requested_at=datetime.now(timezone.utc).isoformat(),
        )
    return dict(
        **origin,
        **typed,
        format=_FORMAT,
        run_id=run_id,
        scopes=scopes,
        supplements=[
            dict(stage=k[0], endpoint=k[1], snapshot_id=v)
            for k, v in sorted(extra.items())
        ],
        items=items,
        results=results,
        proofs=session.packets if session else {},
        summary=dict(
            status="partial" if pending else "available",
            total=len(items),
            completed=len(items) - len(pending),
            fact_reads=session.reads if session else 0,
            pending=pending,
        ),
    )
