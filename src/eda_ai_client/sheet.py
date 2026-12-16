"""Read a work list from one run. Retain full evidence outside model context."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from http.client import HTTPException
from typing import Any

from .client import EdaAiClient, EdaAiError
from .facts import verify_facts
from .inspections import FLOW_STAGES, StageSession, _power_plan, compile_inspection
from .reports import compile_report, match_report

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


def _plan(item):
    labels = {s: s for s in FLOW_STAGES}
    question = item["question"]
    schema = item.get("answer_schema")
    power = _power_plan(question, labels, None, schema, None, report=schema is not None)
    if power:
        return power
    if schema is None:
        return compile_inspection(question, labels)
    return compile_report(question, labels, schema)


def _stages(plan):
    return [plan[key] for key in ("snapshot", "via", "to", "stage") if key in plan]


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

    def call(self, arguments):
        _, sid, query = self._bind_call(arguments)
        key = _key(sid, query)
        if key in self.cached:
            packet = self.cached[key]
            result = self.replay(deepcopy(packet), receipt=packet["data"]["receipt"])
        elif self.offline:
            return dict(status="needs_evidence", reason="no exact saved read")
        else:
            self.reads += 1
            result = super().call(arguments)
            packet = self.proof(result["receipt"])
            self.cached[key] = packet
        self.packets[result["receipt"]] = packet
        return result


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


def read_sheet(
    client: EdaAiClient,
    run_id: str,
    questions: list[str] | None = None,
    *,
    certified: list[dict[str, Any]] | None = None,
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
    if questions is not None and certified is not None:
        items = _requests(questions, None)
        templates = [
            (row["question"], row["answer_schema"], _plan(row))
            for row in _requests(None, certified)
        ]
        plans = []
        for item in items:
            match = match_report(
                item["question"], {s: s for s in FLOW_STAGES}, templates
            )
            if match:
                item["answer_schema"] = match[0]
            plans.append(match[1] if match else None)
    else:
        items = _requests(questions, certified)
        plans = [_plan(item) for item in items]
    labels = dict.fromkeys(s for plan in plans if plan for s in _stages(plan))
    scopes = _bind(client, run_id, labels, prior.get("scopes", {}), offline)
    extra, problems = _supplements(
        client, scopes, plans, prior.get("supplements", []), offline
    )
    session = (
        _Reads(client, scopes, extra, prior.get("proofs", {}), offline)
        if scopes
        else None
    )
    results = {}
    pending = []
    for item, plan in zip(items, plans):
        row = _answer(session, scopes, plan, item.get("answer_schema"), extra, problems)
        results[item["id"]] = row
        if row["status"] != "available":
            pending.append(
                dict(
                    id=item["id"],
                    question=item["question"],
                    **{
                        k: row[k]
                        for k in ("status", "reason", "stages", "missing")
                        if row.get(k)
                    },
                )
            )
    return dict(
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
