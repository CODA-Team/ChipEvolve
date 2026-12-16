"""Bind one complete read to each run independently. No cross-run subtraction."""

from __future__ import annotations

import re
from typing import Callable

from .client import EdaAiClient, EdaAiError
from .inspections import StageSession, compile_inspection

FLOW_STAGES = (
    "input",
    "floorplan",
    "place",
    "cts",
    "global_route",
    "detailed_route",
    "finish",
)


def scan_runs(
    client: EdaAiClient,
    runs: list[str],
    question: str,
    *,
    stages: list[str] | None = None,
    exceptions_only: bool = False,
    on_proof: Callable[[str, dict], None] | None = None,
) -> dict:
    """Apply one explicit stage report or measurement to independently pinned runs."""
    if (
        not isinstance(runs, list)
        or not runs
        or not all(isinstance(r, str) and r and r == r.strip() for r in runs)
        or len(set(runs)) != len(runs)
    ):
        raise ValueError("expected distinct nonempty run IDs")
    if stages is not None and (
        not isinstance(stages, list)
        or not stages
        or not all(
            isinstance(s, str) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", s)
            for s in stages
        )
        or len(set(stages)) != len(stages)
    ):
        raise ValueError("expected distinct stage labels")
    labels = stages or FLOW_STAGES
    plan = compile_inspection(question, {s: s for s in labels})
    if not plan or plan["task"] not in {
        "measure",
        "stage_facts",
        "inventory_history",
        "region_counts",
        "region_macros",
    }:
        raise ValueError(
            "name a stage and request a stage report, inventory history, region or numeric measurement"
        )
    used = [plan[k] for k in ("snapshot", "via", "to") if k in plan]
    if stages is not None and set(used) != set(stages):
        raise ValueError("stage bindings must match the question")
    checking = bool(re.search(r"[=<>]", plan.get("measures", "")))
    if exceptions_only and not checking:
        raise ValueError("--exceptions-only requires a numeric condition")
    rows = []
    matched = failed = unavailable = 0
    for run in runs:
        try:
            session = StageSession.from_run(client, run, used)
            result = session.inspect(plan)
        except EdaAiError:
            rows.append(
                dict(
                    run_id=run,
                    status="needs_investigation",
                    reason="run binding, retrieval or receipt verification failed",
                )
            )
            unavailable += 1
            continue
        if on_proof:
            on_proof(run, session.proof(result["receipt"]))
        if result["status"] != "available":
            unavailable += 1
        elif checking:
            verdict = result["answer"].get("all_match")
            if type(verdict) is not bool:
                rows.append(
                    dict(
                        run_id=run,
                        status="needs_investigation",
                        reason="missing verdict",
                    )
                )
                unavailable += 1
                continue
            if verdict:
                matched += 1
                if exceptions_only:
                    continue
            else:
                failed += 1
        rows.append(dict(run_id=run, **result))
    report = dict(
        status="partial" if unavailable else "available",
        plan=plan,
        total=len(runs),
        unavailable=unavailable,
        results=rows,
        exceptions_only=exceptions_only,
    )
    if checking:
        report.update(matched=matched, unmatched=failed)
    return report
