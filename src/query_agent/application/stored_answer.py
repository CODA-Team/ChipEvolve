"""Deliver the verified answer directly. The checkpoint retains its full proof."""

import json
from typing import Any, cast

from query_agent.domain.evidence import Evidence, EvidenceStatus
from query_agent.domain.investigation import AnswerClaim, InvestigationAnswer

from .investigation_context import fact_content


def format_metrics(rows: dict[str, Any], delta: dict[str, Any] | None = None) -> str:
    return ", ".join(
        f"{name}={row['value']} {row['unit']}"
        + (" @" + row["corner"] if row.get("corner") else "")
        + (" scene=" + row["scene"] if row.get("scene") else "")
        + (f" (Δ {delta[name]:+.10g} {row['unit']})" if delta is not None else "")
        for name, row in rows.items()
    )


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


def stored_answer(item: Evidence, question: str) -> InvestigationAnswer | None:
    facts = fact_content(item)
    if not facts or facts["missing_fields"] or item.status != EvidenceStatus.SUFFICIENT:
        return None
    selectors = cast(dict[str, str], facts["selectors"])
    task = selectors["task"]
    data = cast(dict[str, Any], facts["answer"])
    if task == "pair" and data.get("examples_truncated"):
        return None
    chinese = any("\u4e00" <= c <= "\u9fff" for c in question)
    try:
        text = _summary(task, data, chinese)
    except (KeyError, TypeError, ValueError):
        return None
    if not text:
        return None
    if len(text) > 1400:
        text = (
            "完整结果见结构化数据" if chinese else "See complete structured result"
        ) + f" ({task})"
    return InvestigationAnswer(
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
