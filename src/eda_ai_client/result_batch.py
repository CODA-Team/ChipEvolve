"""Answer complete questions from complete, verified reads of the same bindings."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .facts import FactSession

_FILTERS = ("corner", "scene", "group", "endpoint", "startpoint")


def _project(data, sid, query):
    """Only narrow fields with identical semantics. Never sort or infer new facts."""
    source = data["selectors"]
    if any(query.get(k) != source.get(k) for k in _FILTERS):
        return None

    def cited(label, expected):
        item = data["proof"][label]
        refs = item["sources"]
        return (
            item["snapshot"]["snapshot_id"] == expected
            and isinstance(refs, list)
            and bool(refs)
            and all(
                isinstance(r["artifact_id"], str)
                and r["artifact_id"].strip()
                and re.fullmatch("[0-9a-f]{64}", r["sha256"])
                for r in refs
            )
        )

    answer = data["answer"]
    kind, task = source["task"], query["task"]
    origin = data["snapshot_id"]
    if task == "stage_facts" and kind == task and origin == sid:
        from .stage_view import section_values

        parts = set(query["sections"].split(","))
        if parts - set(source["sections"].split(",")):
            return None
        labels = {
            "inventory": ("population", "inventory"),
            "max": ("worst.max",),
            "min": ("worst.min",),
        }
        if all(cited(k, sid) for part in parts for k in labels.get(part, (part,))):
            return section_values(answer, query["sections"])
        return None
    if task in ("grid_rank", "hotspots") and kind in (task, "hotspots"):
        # grid.verified already checked the full rank order and region proofs.
        limit = int(query.get("limit", 1))
        if (
            origin != sid
            or query["layers"] != source["layers"]
            or limit > int(source.get("limit", 1))
        ):
            return None
        cells = answer["cells"][:limit]
        if task == "grid_rank":
            cells = [{k: v for k, v in row.items() if k != "overlap"} for row in cells]
        return dict(answer, cells=cells)
    if task in ("metrics", "compare"):
        allowed = ("metrics", "summary") if task == "metrics" else ("compare", "review")
        if kind not in allowed or sid != origin or query.get("to") != source.get("to"):
            return None
        if kind in ("summary", "review"):
            answer = answer["metrics"]
        names = query["names"].split(",")

        def select(rows):
            return {k: rows[k] for k in names}

        if source.get("names") and set(names) - set(source["names"].split(",")):
            return None
        if task == "metrics":
            return select(answer) if all(cited(k, sid) for k in names) else None
        if not all(
            cited("baseline." + k, sid) and cited("candidate." + k, query["to"])
            for k in names
        ):
            return None
        for k in names:
            before, after = answer["baseline"][k], answer["candidate"][k]
            if (
                any(before.get(f) != after.get(f) for f in ("unit", "corner", "scene"))
                or after["value"] - before["value"]
                != answer["candidate_minus_baseline"][k]
            ):
                return None
        return dict(
            baseline=select(answer["baseline"]),
            candidate=select(answer["candidate"]),
            candidate_minus_baseline=select(answer["candidate_minus_baseline"]),
            interpretation=answer["interpretation"],
        )
    if task == "inventory" and kind == "summary" and sid == source["physical"]:
        return answer["inventory"] if cited("inventory", sid) else None
    if (
        task == "changes"
        and kind == "review"
        and sid == source["physical"]
        and query["to"] == source["to_physical"]
        and query.get("limit", "3") == source.get("limit", "3")
        and cited("baseline", sid)
        and cited("candidate", query["to"])
    ):
        return answer["changes"]
    if task not in ("critical", "profile") or kind not in (
        "critical",
        "profile",
        "summary",
    ):
        return None
    if task == "profile" and kind != "profile":
        return None
    if kind == "summary":
        origin = source["timing"]
        answer = answer["timing"]
    requested = int(query.get("limit", "1"))
    if origin != sid or requested > int(source.get("limit", "1")):
        return None
    check = query.get("check", "setup")
    checks = ("setup", "hold") if check == "both" else (check,)
    result = {}
    for key in checks:
        if source.get("check", "setup") not in (key, "both"):
            return None
        group = answer[key]
        if group["domain"] != "stored sample only" or len(group["paths"]) != min(
            group["matching"], int(source.get("limit", "1"))
        ):
            return None
        paths = group["paths"][:requested]
        if not paths or not all(
            cited(key + "." + row["path_id"], sid) for row in paths
        ):
            return None
        if kind == "profile" and task == "critical":
            paths = [
                {k: v for k, v in row.items() if k != "reported_peaks"} for row in paths
            ]
        result[key] = dict(group, paths=paths)
    return result


def _priority(plan):
    """Only reorder explicitly requested operations. No speculative broad reads."""
    return (
        plan.get("task") not in ("summary", "review"),
        -len(plan.get("names", "").split(",")),
        plan.get("check") != "both",
        -int(plan.get("limit", 1)),
        plan.get("task") not in ("profile", "hotspots"),
    )


def _combined(plans):
    """Group only explicitly requested fields under identical filters."""
    groups = {}
    for plan in plans:
        key = {
            "stage_facts": "sections",
            "metrics": "names",
            "compare": "names",
            "critical": "check",
            "profile": "check",
        }.get(plan["task"])
        if not key:
            continue
        rest = dict(plan)
        value = rest.pop(key)
        group = groups.setdefault((key, tuple(sorted(rest.items()))), {})
        group.update(dict.fromkeys(value.split(",")))
    for (key, fields), values in groups.items():
        if len(values) > 1:
            yield dict(fields, **{key: ",".join(values) if key != "check" else "both"})


def read_questions(
    session: FactSession,
    questions: Iterable[str],
    saved: Mapping[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    if isinstance(questions, str):
        raise ValueError("expected separate questions")
    items = list(questions)
    if not items or any(not isinstance(q, str) for q in items):
        raise ValueError("expected a nonempty sequence of questions")
    plans = {q: session._question(q) for q in dict.fromkeys(items)}
    checks = {q: p["ppa_check"] for q, p in plans.items() if "ppa_check" in p}
    path_schemas = {q: p["path_schema"] for q, p in plans.items() if "path_schema" in p}
    for q in (*checks, *path_schemas):
        plans[q] = plans[q]["read"]
    proofs = {}
    exact = {}

    def keep(result, packet):
        data = packet["data"]
        key = (data["snapshot_id"], tuple(sorted(data["selectors"].items())))
        if key in exact and exact[key]["receipt"] != result["receipt"]:
            raise ValueError("conflicting receipts for the same request")
        exact[key] = result
        proofs[result["receipt"]] = packet

    if saved is not None:
        if not isinstance(saved, Mapping):
            raise ValueError("expected a receipt-to-packet mapping")
        for receipt, packet in saved.items():
            keep(session.replay(packet, receipt=receipt), deepcopy(packet))

    def lookup(plan):
        alias, sid, query = session._bind_call(plan)
        key = (sid, tuple(sorted(query.items())))
        if hit := exact.get(key):
            return session._finish(plan, dict(deepcopy(hit), snapshot=alias))
        if query["task"] in (
            "stage_facts",
            "grid_rank",
            "hotspots",
            "metrics",
            "compare",
            "inventory",
            "changes",
            "critical",
            "profile",
        ):
            for receipt, packet in proofs.items():
                if packet["status"] != "available":
                    continue
                try:
                    subset = _project(packet["data"], sid, query)
                except (KeyError, TypeError, ValueError):
                    continue
                if subset is not None:
                    return dict(
                        snapshot=alias,
                        task=query["task"],
                        status="available",
                        answer=deepcopy(subset),
                        missing=[],
                        source_receipt=receipt,
                        projection=dict(snapshot_id=sid, selectors=query),
                    )
        return None

    def fetch(plan):
        row = session.call(plan)
        keep(row, session.proof(row["receipt"]))
        return session._finish(plan, deepcopy(row))

    results = {q: plan for q, plan in plans.items() if "task" not in plan}
    reads = sorted(
        ((q, p) for q, p in plans.items() if "task" in p),
        key=lambda item: _priority(item[1]),
    )
    if saved is None:
        for q, plan in reads:
            if plan["task"] in ("summary", "review"):
                results[q] = lookup(plan) or fetch(plan)
        remaining = (
            plan for q, plan in reads if q not in results and lookup(plan) is None
        )
        for plan in _combined(remaining):
            if lookup(plan) is None:
                fetch(plan)

    for question, plan in reads:
        if question in results:
            continue
        result = lookup(plan)
        if result is None:
            result = (
                fetch(plan)
                if saved is None
                else dict(
                    status="needs_investigation",
                    reason="no complete matching saved read",
                )
            )
        results[question] = result
    if path_schemas:
        from .path_view import project_trace

        for q, schema in path_schemas.items():
            results[q] = project_trace(results[q], schema)
    if checks:
        from .ppa_checks import checked

        for q, check in checks.items():
            row = results[q]
            receipt = row.get("source_receipt") or row.get("receipt")
            if receipt:
                results[q] = checked(check, row, proofs[receipt], session._measured)
    return dict(results={q: results[q] for q in plans}, proofs=proofs)
