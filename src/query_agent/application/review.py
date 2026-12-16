"""Render fully bound measured results without retyping values in a model."""

import hashlib
import math
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Any, cast
from urllib.parse import quote

from query_agent.domain.evidence import Evidence, EvidenceStatus, evidence_bytes
from query_agent.domain.investigation import AnswerClaim, InvestigationState

from .investigation_context import fact_content
from .stored_answer import format_metrics


@dataclass(frozen=True)
class MeasuredReview:
    claim: AnswerClaim
    readings: str


def _readings(groups: list[dict[str, Any]]) -> str:
    """A decision aid. Keep the cited original values in the separate claim."""
    lines = ["Measured only. Causes and other corners unknown."]
    paired = len(groups) == 2
    if paired:
        lines.append("Baseline -> candidate (change from baseline)")
    for name, result in groups[0].items():
        power = result["unit"] == "W"
        unit = "mW" if power else result["unit"]
        conditions = " ".join(
            str(result[k]) for k in ("corner", "scene") if result.get(k)
        )
        # Express the difference of the displayed decimals, avoiding float
        # cancellation and exponent notation in small power changes.
        with localcontext() as ctx:
            ctx.prec = 700
            values = [Decimal(str(group[name]["value"])) for group in groups]
            line = (
                name
                + " "
                + conditions
                + " "
                + " -> ".join(f"{v * (1000 if power else 1):f} {unit}" for v in values)
            )
            if paired:
                diff = values[1] - values[0]
                if not diff:
                    line += " (unchanged)"
                else:
                    direction = "increased" if diff > 0 else "decreased"
                    delta_unit = "uW" if power else unit
                    size = abs(diff) * (1000000 if power else 1)
                    line += f" ({direction} by {size:f} {delta_unit})"
            lines.append(line)
    return "\n".join(lines)


def measured_review(item: Evidence, state: InvestigationState) -> MeasuredReview | None:
    """Only the original result roles and verified full packets can supply a claim."""
    sid = item.scope.snapshot_id
    if (
        item.status != EvidenceStatus.SUFFICIENT
        or item.provenance.provider != "data-interface"
        or not sid
        or not item.locator.uri.endswith("/snapshots/" + quote(sid, safe="") + "/facts")
    ):
        return None
    try:
        facts = fact_content(item)
        if not facts or facts["missing_fields"]:
            return None
        selectors = cast(dict[str, str], facts["selectors"])
        task = selectors["task"]
        if task not in ("summary", "review"):
            return None
        packet = cast(dict[str, Any], item.content)["data"]
        if (
            packet["snapshot_id"] != sid
            or hashlib.sha256(evidence_bytes(item.content)).hexdigest()
            != item.provenance.source_hash
        ):
            return None
        paired = task == "review"
        data = cast(dict[str, Any], facts["answer"])["metrics"]
        rows = [data["baseline"], data["candidate"]] if paired else [data]
        roles = ["baseline", "candidate"] if paired else ["subject"]
        ids = [sid, selectors["to"]] if paired else [sid]
        known = {s.snapshot_id: s for s in state.scopes if s.parent_snapshot_id is None}
        if len({known[i].run_id for i in ids}) != len(ids):
            return None
        for role, source, group in zip(roles, ids, rows, strict=True):
            scope = known[source]
            identity = scope.model_dump(
                include={"snapshot_id", "design_id", "stage", "revision_id", "run_id"}
            )
            if scope.role != role or "metrics" not in scope.fact_domains or not group:
                return None
            prefix = "to_" if role == "candidate" else ""
            for domain in ("timing", "physical"):
                bound = known[selectors[prefix + domain]]
                if (
                    domain not in bound.fact_domains
                    or bound.role != role
                    or (bound.design_id, bound.run_id, bound.revision_id)
                    != (scope.design_id, scope.run_id, scope.revision_id)
                ):
                    return None
            if source == sid and item.scope.model_dump() != identity:
                return None
            for name, row in group.items():
                key = role + "." + name if paired else name
                if (
                    not name
                    or packet["proof"][key]["snapshot"] != identity
                    or type(row["value"]) not in (int, float)
                    or not math.isfinite(row["value"])
                    or not isinstance(row["unit"], str)
                    or not row["unit"]
                ):
                    return None
        chinese = any("\u4e00" <= c <= "\u9fff" for c in state.question)
        if paired:
            base, target = rows
            delta = data["candidate_minus_baseline"]
            if (
                set(base) != set(target)
                or set(delta) != set(base)
                or any(
                    any(
                        base[k].get(t) != target[k].get(t)
                        for t in ("unit", "scene", "corner")
                    )
                    or type(delta[k]) not in (int, float)
                    or not math.isfinite(delta[k])
                    or delta[k] != target[k]["value"] - base[k]["value"]
                    for k in base
                )
            ):
                return None
            label = "基线" if chinese else "Baseline"
            candidate = (
                "候选 (Δ 为候选减基线)"
                if chinese
                else "Candidate (Δ candidate minus baseline)"
            )
            text = (
                f"{label} [{sid}] {format_metrics(base)}. "
                f"{candidate} [{selectors['to']}] {format_metrics(target, delta)}"
            )
        else:
            text = f"[{sid}] {format_metrics(data)}"
        claim = AnswerClaim(
            kind="comparison" if paired else "fact",
            certainty="observed",
            text=text,
            evidence_ids=[item.evidence_id],
        )
        return MeasuredReview(claim, _readings(rows))
    except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError):
        return None
