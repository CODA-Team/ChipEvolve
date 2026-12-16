"""Deliver the verified answer directly. The checkpoint retains its full proof."""

import json
from decimal import Decimal, localcontext
from typing import Any, NamedTuple, cast

from query_agent.domain.evidence import Evidence, EvidenceStatus
from query_agent.domain.investigation import (
    AnswerClaim,
    FixedScope,
    InvestigationAnswer,
)
from query_agent.ports.investigation import FactPlanner

from .investigation_context import fact_content


def format_metrics(rows: dict[str, Any], delta: dict[str, Any] | None = None) -> str:
    return ", ".join(
        f"{name}={row['value']} {row['unit']}"
        + (" @" + row["corner"] if row.get("corner") else "")
        + (" scene=" + row["scene"] if row.get("scene") else "")
        + (f" (Δ {delta[name]:+.10g} {row['unit']})" if delta is not None else "")
        for name, row in rows.items()
    )


class StoredAnswer(NamedTuple):
    answer: InvestigationAnswer
    data: dict[str, Any]
    derivation: str | None


def _scaled(value: str, shift: int) -> str:
    # Display the exact checked decimal, including boundaries finer than a float.
    with localcontext() as ctx:
        ctx.prec = len(value) + shift
        return format(Decimal(value).scaleb(shift).normalize(), "f")


def _condition_summary(data: dict[str, Any], chinese: bool) -> str:
    yes, no = ("是", "否") if chinese else ("Yes", "No")
    readings = data["measurements"]
    paired = len(data["snapshot_ids"]) == 2
    if paired:
        readings = readings["candidate"]
    first = readings[data["checks"][0]["field"]]
    label = yes if data["matched"] else no
    label += " @" + first["corner"]
    if first.get("scene"):
        label += " scene=" + first["scene"]
    if paired:
        label += (
            " (候选值, Δ 为候选减基线)"
            if chinese
            else " (candidate, Δ candidate minus baseline)"
        )
    parts: list[str] = []
    for term in data["checks"]:
        field = ("Δ" if term["change"] else "") + term["field"]
        unit = term["unit"]
        shift = 0
        if unit == "W":
            shift, unit = (6, "µW") if term["change"] else (3, "mW")
        elif unit == "ns":
            shift, unit = 3, "ps"
        actual = _scaled(term["actual"], shift)
        rhs = _scaled(term["limit"], shift)
        if "limit_field" in term:
            rhs = term["limit_field"] + "=" + rhs
        verdict = yes if term["matched"] else no
        parts.append(f"{field}={actual} {unit} ({term['op']} {rhs} {unit}? {verdict})")
    joiner = (
        (" 且 " if chinese else " AND ")
        if data["mode"] == "all"
        else (" 或 " if chinese else " OR ")
    )
    return label + "  " + joiner.join(parts)


def _summary(task: str, data: dict[str, Any], chinese: bool) -> str:
    if task == "metrics":
        return format_metrics(data)
    if task in ("compare", "review"):
        metrics = data["metrics"] if task == "review" else data
        label = (
            "候选值 (Δ 为候选减基线) "
            if chinese
            else "Candidate (Δ candidate minus baseline) "
        )
        result = label + format_metrics(
            metrics["candidate"], metrics["candidate_minus_baseline"]
        )
        if task == "review":
            changes = data["changes"]["master_changed_count"]
            result += (
                f"。{changes} 个同名实例更换 master。各取样本最差路径。无因果推断。"
                if chinese
                else f". {changes} matched instances changed master. "
                "Independent sampled minima, no causal inference."
            )
        return result
    if task == "summary":
        label = (
            "。路径仅限已存样本。" if chinese else ". Paths from stored samples only."
        )
        return format_metrics(data["metrics"]) + label
    if task in ("critical", "profile"):
        parts = ["已存路径样本" if chinese else "Stored sample only"]
        for check, rows in data.items():
            for path in rows["paths"]:
                parts.append(
                    f"{check} {path['startpoint']} → {path['endpoint']} "
                    f"slack={path['slack_ns']} ns, "
                    f"cell={path['cell_increment_ns']:.9g} ns, "
                    f"wire={path['wire_increment_ns']:.9g} ns"
                    + (" @" + path["corner"] if path.get("corner") else "")
                )
                if task == "profile":
                    peaks = path["reported_peaks"]
                    slew, load = peaks["slew"], peaks["load"]
                    parts.append(
                        f"peak slew={slew['max_value_ns']:.9g} ns @{slew['pin']}, "
                        f"load={load['max_value_ff']:.9g} fF @{load['pin']}"
                    )
        return "\n".join(parts)
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def stored_answer(
    item: Evidence, question: str, scopes: list[FixedScope], planner: FactPlanner
) -> StoredAnswer | None:
    facts = fact_content(item)
    if not facts or facts["missing_fields"] or item.status != EvidenceStatus.SUFFICIENT:
        return None
    selectors = cast(dict[str, str], facts["selectors"])
    task = selectors["task"]
    data = cast(dict[str, Any], facts["answer"])
    condition = planner.condition(question, scopes, item)
    if condition is not None:
        data = condition
    if task == "pair" and data.get("examples_truncated"):
        return None
    chinese = any("\u4e00" <= c <= "\u9fff" for c in question)
    try:
        text = (
            _condition_summary(data, chinese)
            if condition is not None
            else _summary(task, data, chinese)
        )
    except (KeyError, TypeError, ValueError):
        return None
    if not text:
        return None
    if len(text) > 1400:
        text = (
            "完整结果见结构化数据" if chinese else "See complete structured result"
        ) + f" ({task})"
    answer = InvestigationAnswer(
        outcome="answered",
        summary=text,
        structured_answer_json=json.dumps(
            data, ensure_ascii=False, separators=(",", ":")
        ),
        claims=[
            AnswerClaim(
                text=text,
                evidence_ids=[item.evidence_id],
                kind="comparison" if "to" in selectors else "fact",
                certainty="observed",
            )
        ],
    )
    return StoredAnswer(answer, data, "ppa_check" if condition is not None else None)
