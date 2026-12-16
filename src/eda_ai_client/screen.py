"""Screen a fixed cohort of measured final PPA results through verified comparisons."""

from __future__ import annotations

import math
import operator
import re
from collections import Counter
from collections.abc import Callable, Mapping
from decimal import Decimal, localcontext
from typing import Any

from .client import EdaAiClient, EdaAiError
from .facts import FactSession

# Extrema use a host-supplied direction. Tradeoffs use the six native directions.
_FIELDS = {
    "WS": ("finish__timing__setup__ws", "ns"),
    "HOLD_WS": ("finish__timing__hold__ws", "ns"),
    "TNS": ("finish__timing__setup__tns", "ns"),
    "HOLD_TNS": ("finish__timing__hold__tns", "ns"),
    "POWER_TOTAL": ("finish__power__total", "W"),
    "AREA": ("finish__design__instance__area", "um^2"),
}
_OPS = {
    "<": operator.lt,
    "<=": operator.le,
    "=": operator.eq,
    ">=": operator.ge,
    ">": operator.gt,
}
_NAMES = ",".join(_FIELDS)


def _terms(where: str) -> list[tuple[str, str, str, str]]:
    if (
        not isinstance(where, str)
        or len(where) > 2048
        or any(not c.isprintable() for c in where)
    ):
        raise ValueError("expected comma-separated PPA conditions")
    terms = []
    for term in where.split(",") if where else []:
        m = re.fullmatch(
            r"(delta_)?([A-Z_]+)\s*(<=|>=|=|<|>)\s*(base|-?[0-9]{1,20}(?:\.[0-9]{1,24})?)",
            term.strip(),
            re.ASCII,
        )
        if not m or m[2] not in _FIELDS or (m[1] and m[4] == "base"):
            raise ValueError(
                f"expected e.g. WS>=0,POWER_TOTAL<base or delta_AREA<=0 in native units ({_NAMES})"
            )
        item = m.groups("")
        if item in terms:
            raise ValueError("duplicate PPA condition")
        terms.append(item)
    return terms


_METRICS = {
    **{name.lower(): name for name in _FIELDS},
    "power": "POWER_TOTAL",
    "total power": "POWER_TOTAL",
    "功耗": "POWER_TOTAL",
    "总功耗": "POWER_TOTAL",
    "功耗总和": "POWER_TOTAL",
    "面积": "AREA",
    "单元面积": "AREA",
    "cell area": "AREA",
    "setup slack": "WS",
    "hold slack": "HOLD_WS",
}
_DIRECTION = {
    "min": "minimum",
    "lowest": "minimum",
    "minimum": "minimum",
    "smallest": "minimum",
    "最小": "minimum",
    "最低": "minimum",
    "最高": "maximum",
    "最大": "maximum",
    "max": "maximum",
    "maximum": "maximum",
    "highest": "maximum",
    "largest": "maximum",
}


_CN_OBJECT = r"(?:候选(?:方案|人|者)?|(?:芯片)?运行(?:记录)?|方案)"
_EN_OBJECT = r"(?:candidate|design|(?:chip )?run)"
_CN_SUBJECT = rf"(?:请问)?(?:哪一个|哪个|哪位)(?:{_CN_OBJECT}|设计)?的?\s*"
_EN_SUBJECT = (
    rf"(?:which|what) (?:(?:{_EN_OBJECT}|one) )?(?:has|gives|yields|achieves) (?:the )?"
)
_COMPARISONS = {
    "less than or equal to": "<=",
    "greater than or equal to": ">=",
    "less than": "<",
    "greater than": ">",
    "大于等于": ">=",
    "小于等于": "<=",
    "不超过": "<=",
    "不低于": ">=",
    "大于": ">",
    "小于": "<",
    "等于": "=",
}


def _condition(text: str) -> str | None:
    """Normalize each complete predicate. Never discard unfamiliar qualifiers."""
    parts = re.split(r"(?:\s+and\s+|且|和|，|、|,)", text, flags=re.I | re.ASCII)
    normalized = []
    for part in parts:
        match = re.fullmatch(
            r"(.+?)\s*(<=|>=|≥|≤|=|<|>|"
            + "|".join(_COMPARISONS)
            + r")\s*(base|基准值?|基线|-?[0-9]+(?:\.[0-9]+)?)",
            part.strip().lower(),
        )
        if not match:
            return None
        field, op, value = match.groups()
        delta = field.startswith("delta_")
        key = _METRICS.get(field.removeprefix("delta_").strip())
        if not key:
            return None
        op = _COMPARISONS.get(op, op).replace("≥", ">=").replace("≤", "<=")
        if value in ("基准", "基准值", "基线"):
            value = "base"
        normalized.append(("delta_" if delta else "") + key + op + value)
    where = ",".join(normalized)
    try:
        _terms(where)
    except ValueError:
        return None
    return where


def _screen_parts(text: str) -> tuple[str, str | None]:
    """Split one extremum and its condition, retaining all unsupported words."""
    text = re.sub(r"^(?:请)?(?:帮我)?(?:找出|寻找|选出|挑出|找一个)\s*", "", text)
    text = re.sub(r"^(?:please |can you |check )", "", text)
    text = re.sub(
        rf"^(?:(?:find|pick|select) (?:the )?)?{_EN_OBJECT} with (?:the )?", "", text
    )
    text = re.sub("^" + _CN_SUBJECT, "", text)
    text = re.sub(rf"的{_CN_OBJECT}$", "", text).strip()
    prefix = re.fullmatch(
        r"(?:(?:among |of )?candidates (?:where|with|satisfying|meeting|that satisfy) |if |when |在(?:满足|应用|过滤条件)?|当|满足)"
        r"(.+)",
        text,
    )
    if prefix:
        parts = re.fullmatch(
            rf"(.+?)\s*的?{_CN_OBJECT}中\s*[,，]?\s*(.+)", prefix[1]
        ) or re.fullmatch(r"(.+)\s*[,，]\s*(.+)", prefix[1])
        if not parts:
            return text, None
        condition, body = parts.groups()
        condition = re.sub(
            r"\s*(?:的?(?:条件下|情况下)|(?:过滤条件)?后)$", "", condition.strip()
        )
        return body, _condition(condition)
    suffix = re.fullmatch(
        r"(.+?),?\s+(?:if|where|when|with|while satisfying|ensuring|after filtering(?: with| for)?|among candidates (?:that satisfy|with|satisfying))\s+(.+)",
        text,
    ) or re.fullmatch(
        r"(.+?)\s*(?:[,，]\s*且?|且)(?:(?:必须|需)?满足|条件为)\s*(.+)", text
    )
    if suffix:
        return suffix[1], _condition(suffix[2])
    return text, ""


def compile_screen(question: str) -> dict[str, str] | None:
    """Recognize a complete request for a PPA extremum and optional explicit filters."""
    if (
        not isinstance(question, str)
        or len(question) > 1024
        or not question.isprintable()
    ):
        return None
    text = question.strip().rstrip("?？。.").strip().lower()
    text, where = _screen_parts(text)
    if where is None:
        return None
    body = re.sub(
        r"^(?:" + _CN_SUBJECT + "|" + _EN_SUBJECT + r"|具有\s*)", "", text.strip()
    )
    body = re.sub(
        r"(?:的)?(?:候选(?:方案)?|方案)?(?:是哪个|是哪一个|是哪种)$", "", body
    ).strip()
    body = re.sub(rf"的(?:{_CN_OBJECT}|那个)$", "", body).strip()
    body = re.sub(r"(?: value|\s*值)$", "", body).strip()
    for direction, action in _DIRECTION.items():
        for pattern in (rf"{direction}\s*的?\s*(.+)", rf"(.+?)\s*的?{direction}"):
            match = re.fullmatch(pattern, body)
            if match and (metric := _METRICS.get(match[1].strip())):
                return {action: metric, "where": where}
    return None


def _number(value: Any) -> bool:
    return (type(value) is float and math.isfinite(value)) or (
        type(value) is int and abs(value) < 10**308
    )


def _validate(row: Mapping[str, Any]) -> None:
    if (
        not isinstance(row, Mapping)
        or not isinstance(row.get("snapshot_ids"), Mapping)
        or not isinstance(row.get("metrics"), Mapping)
    ):
        raise ValueError("expected an explicit measured result")
    for field in ("design_id", "run_id", "objective_id", "condition_id", "orfs"):
        value = (row["snapshot_ids"] if field == "orfs" else row).get(field)
        if (
            not isinstance(value, str)
            or not value
            or not value.isprintable()
            or value != value.strip()
        ):
            raise ValueError(f"missing result identity: {field}")
    for field, _ in _FIELDS.values():
        value = row["metrics"].get(field)
        if not _number(value) or (
            field in (_FIELDS["AREA"][0], _FIELDS["POWER_TOTAL"][0]) and value < 0
        ):
            raise ValueError(f"invalid or missing measured value: {field}")


def verified_values(proof, rows, prefix, snapshot_id, names, *, expected=None):
    """Bind final metric values to their original source and a common evaluation."""
    expected = expected if expected is not None else {}
    values = {}
    context = None
    origin = None
    for name in names:
        key, unit = _FIELDS[name]
        source = proof[prefix + name]
        conditions = (
            proof[source["same_conditions_as"]]
            if "same_conditions_as" in source
            else source
        )
        evaluation = conditions["evaluation_conditions"]
        obs = rows[name]
        snapshot = source["snapshot"]
        value = obs["value"]
        identity = (
            evaluation,
            source["authoritative_source"],
            obs.get("corner"),
            obs.get("scene"),
        )
        if (
            snapshot["snapshot_id"] != snapshot_id
            or (origin is not None and snapshot != origin)
            or any(
                not isinstance(record[k], str)
                or not record[k].strip()
                or (k in expected and expected[k] != record[k])
                for record, keys in (
                    (snapshot, ("run_id", "design_id")),
                    (evaluation, ("objective_id", "condition_id")),
                )
                for k in keys
            )
            or ("conditions" in expected and evaluation != expected["conditions"])
            or snapshot["stage"] != "finish"
            or not isinstance(evaluation["corner"], str)
            or not evaluation["corner"].strip()
            or (
                obs.get("scene") is not None
                and (not isinstance(obs["scene"], str) or not obs["scene"].strip())
            )
            or (
                "units" in evaluation
                and evaluation["units"][
                    {"ns": "time", "W": "power", "um^2": "area"}[unit]
                ]
                != unit
            )
            or evaluation["corner"] != obs.get("corner")
            or not isinstance(source["sources"], list)
            or not source["sources"]
            or not all(
                isinstance(item, Mapping)
                and isinstance(item.get("artifact_id"), str)
                and item["artifact_id"].strip()
                and isinstance(item.get("sha256"), str)
                and re.fullmatch("[0-9a-f]{64}", item["sha256"])
                for item in source["sources"]
            )
            or not isinstance(source["authoritative_source"], str)
            or not source["authoritative_source"].strip()
            or not _number(value)
            or (name in ("POWER_TOTAL", "AREA") and value < 0)
            or (
                "metrics" in expected
                and (
                    not _number(expected["metrics"][key])
                    or value != expected["metrics"][key]
                )
            )
            or not _number(source["raw_value"])
            or source["raw_value"] != value
            or source["raw_key"] != key
            or obs["unit"] != unit
            or (context is not None and context != identity)
        ):
            raise EdaAiError("PPA measurement differs from the pinned result")
        origin = snapshot
        context = identity
        values[name] = value
    return values, context


def _values(frame, side, packet):
    data = packet["data"]
    return verified_values(
        data["proof"],
        data["answer"][side],
        side + ".",
        frame["snapshot_ids"]["orfs"],
        _FIELDS,
        expected=frame,
    )


def _failures(terms, values, base):
    failures = []
    for delta, name, op, target in terms:
        left = Decimal(str(values[name]))
        before = Decimal(str(base[name]))
        if delta:
            left -= before
        right = before if target == "base" else Decimal(target)
        if not _OPS[op](left, right):
            failures.append(delta + name + op + target)
    return failures


def screen_results(
    client: EdaAiClient,
    reference: Mapping[str, Any],
    candidates: list[Mapping[str, Any]],
    *,
    minimum: str | None = None,
    maximum: str | None = None,
    tradeoffs: bool = False,
    loss_ps: str | None = None,
    checks: tuple[str, ...] | list[str] = (),
    where: str = "",
    eligible: set[str] | None = None,
    proofs: Mapping[str, dict] | None = None,
    on_proof: Callable[[str, dict], None] | None = None,
) -> dict:
    """Filter, then return all tied extrema. Missing evidence blocks the answer.

    Use WS, HOLD_WS, TNS, HOLD_TNS (ns), POWER_TOTAL (W), AREA (um^2).
    Conditions are conjunctive. 'base' means the fixed reference measurement.
    The reference is never included in the competition. No model or EF calls.
    For offline use, pass a trusted full run-to-packet map in proofs.
    An eligible set limits the ranking, never the evidence checks.
    Use tradeoffs=True instead of an extremum for a candidate frontier and
    power savings at increasing worst-slack loss budgets. Supply loss_ps
    as comma-separated nonnegative decimal values to evaluate specific limits.
    With tradeoffs, use checks for independent questions against every eligible
    row, irrespective of the frontier or power steps. Inspect each status
    in answer["checks"]. An unresolved question has no matches field.
    """
    if (
        type(tradeoffs) is not bool
        or sum((minimum is not None, maximum is not None, tradeoffs)) != 1
    ):
        raise ValueError("specify exactly one minimum, maximum or tradeoffs")
    if not isinstance(checks, (tuple, list)) or any(
        not isinstance(q, str) or not q.strip() for q in checks
    ):
        raise ValueError("expected separate nonempty PPA questions")
    checks = tuple(checks)
    if checks and not tradeoffs:
        raise ValueError("checks require tradeoffs")
    metric = minimum if minimum is not None else maximum
    if not tradeoffs and (not isinstance(metric, str) or metric not in _FIELDS):
        raise ValueError(f"choose one of {_NAMES}")
    if tradeoffs:
        from .tradeoffs import loss_budgets, tradeoff_answer

        budgets = loss_budgets(loss_ps)
    elif loss_ps is not None:
        raise ValueError("loss_ps requires tradeoffs")
    terms = _terms(where)
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("expected one or more candidates")
    runs = set()
    snapshots = set()
    for row in [reference, *candidates]:
        _validate(row)
        run = row["run_id"]
        sid = row["snapshot_ids"]["orfs"]
        if run in runs or sid in snapshots:
            raise ValueError("expected distinct run and snapshot identities")
        runs.add(run)
        snapshots.add(sid)
        if any(
            row[k] != reference[k]
            for k in ("design_id", "objective_id", "condition_id")
        ):
            raise ValueError("screen needs one design, objective and condition")
    cohort = runs - {reference["run_id"]}
    if eligible is not None and (
        not isinstance(eligible, set) or not eligible <= cohort
    ):
        raise ValueError("eligible runs must be a subset of the candidate list")
    if proofs is not None and (
        not isinstance(proofs, Mapping) or set(proofs) != cohort
    ):
        raise ValueError("saved comparisons must cover the exact candidate list")
    rows = []
    rejected = []
    unavailable = []
    failed: Counter[str] = Counter()
    context = None
    for frame in candidates:
        run = frame["run_id"]
        session = FactSession.from_results(client, reference, frame)
        if proofs is not None:
            # The caller must supply a trusted archive. Still verify every packet,
            # its original direction and its final measurement bindings.
            packet = proofs[run]
            expected = {
                "task": "compare",
                "to": frame["snapshot_ids"]["orfs"],
                "names": _NAMES,
            }
            try:
                data = packet["data"]
                if (
                    data["selectors"] != expected
                    or data["snapshot_id"] != reference["snapshot_ids"]["orfs"]
                ):
                    raise EdaAiError("wrong saved candidate comparison")
                result = session.replay(packet, receipt=data["receipt"])
            except (TypeError, KeyError) as exc:
                raise EdaAiError("invalid saved comparison") from exc
        else:
            try:
                result = session.call(
                    dict(
                        snapshot="metrics",
                        to="candidate.metrics",
                        task="compare",
                        names=_NAMES,
                    )
                )
            except EdaAiError:
                unavailable.append(
                    {"run_id": run, "reason": "read or verification failed"}
                )
                continue
            packet = session.proof(result["receipt"])
        if result["status"] != "available":
            unavailable.append({"run_id": run, "missing": result["missing"]})
            if on_proof:
                on_proof(run, packet)
            continue
        try:
            base, current_context = _values(reference, "baseline", packet)
            values, other = _values(frame, "candidate", packet)
            if (
                packet["data"]["proof"]["baseline.WS"]["snapshot"]
                != packet["data"]["scope"]
                or current_context != other
                or (context is not None and context != current_context)
            ):
                raise EdaAiError(
                    "inconsistent measurements across candidate comparisons"
                )
            context = current_context
            delta = result["answer"]["candidate_minus_baseline"]
            if set(delta) != set(_FIELDS) or any(
                not _number(delta[k]) or delta[k] != values[k] - base[k]
                for k in _FIELDS
            ):
                raise EdaAiError("invalid comparison delta")
        except (TypeError, KeyError, IndexError) as exc:
            raise EdaAiError("incomplete screen evidence") from exc
        with localcontext() as ctx:
            # Enough for the full exponent range of two finite binary64 values.
            ctx.prec = 700
            failures = _failures(terms, values, base)
            # Match the decimal threshold arithmetic in the published differences.
            delta = {
                key: float(Decimal(str(value)) - Decimal(str(base[key])))
                for key, value in values.items()
            }
        if eligible is not None and run not in eligible:
            failures.append("not_eligible")
        if any(not _number(n) for n in delta.values()):
            raise EdaAiError("non-finite comparison delta")
        if failures:
            if tradeoffs:
                rejected.append(
                    dict(run_id=run, failed=failures, receipt=result["receipt"])
                )
            failed.update(failures)
        else:
            rows.append(
                {
                    "run_id": run,
                    "values": values,
                    "delta": delta,
                    "receipt": result["receipt"],
                }
            )
        if on_proof:
            on_proof(run, packet)
    answer = None
    if not unavailable and tradeoffs:
        answer = tradeoff_answer(base, rows, budgets)
        if checks:
            from .ppa_checks import cohort_checks

            answer["checks"] = list(cohort_checks(checks, base, rows))
    elif not unavailable:
        extreme = (min if minimum is not None else max)(
            (row["values"][metric] for row in rows), default=None
        )
        answer = {
            "value": extreme,
            "ties": [row for row in rows if row["values"][metric] == extreme],
        }
    operation = "min" if minimum is not None else "max"
    return {
        "status": "partial" if unavailable else "available",
        "reference": reference["run_id"],
        "operation": "tradeoffs" if tradeoffs else operation,
        **({"rejected": rejected, "loss_ps": loss_ps} if tradeoffs else {}),
        "metric": metric,
        "where": where,
        "eligibility_filter": eligible is not None,
        "units": {k: unit for k, (_, unit) in _FIELDS.items()},
        "total": len(candidates),
        "matched": len(rows),
        "excluded": len(candidates) - len(rows) - len(unavailable),
        "failed_checks": dict(failed),
        "unavailable": unavailable,
        "answer": answer,
    }


def screen_text(
    report: Mapping[str, Any], *, eligibility_label: str = "指定范围内"
) -> str:
    """A directly displayable readout, retaining ties, direction and uncertainty."""
    header = f"以 {report['reference']} 为基线，共检查 {report['total']} 个候选"
    if report["eligibility_filter"]:
        header += f"，仅对{eligibility_label}的候选排序"
    if report["where"]:
        header += f"，要求 {report['where']}"
    if report["operation"] == "tradeoffs":
        from .tradeoffs import describe_tradeoffs

        return describe_tradeoffs(report, header)
    name = report["metric"]
    unit = report["units"][name]
    direction = "最低" if report["operation"] == "min" else "最高"
    if report["status"] != "available":
        missing = "、".join(item["run_id"] for item in report["unavailable"])
        return header + f"。{missing} 的证据不完整，无法确定全组极值。"
    answer = report["answer"]
    if not answer["ties"]:
        return header + "。没有候选满足条件。"
    lines = [
        header
        + f"，满足 {report['matched']} 个。{name} {direction}值 {answer['value']} {unit}。"
    ]
    for item in answer["ties"]:
        changes = [
            f"{key} {value:+} {report['units'][key]}"
            for key, value in item["delta"].items()
            if value
        ]
        diff = "、".join(changes) if changes else "六项指标均无变化"
        lines.append(f"{item['run_id']} 与基线相比，{diff}。")
    return "\n".join([*lines, "以上只比较实测指标。独立验证和采用仍需另行判断。"])
