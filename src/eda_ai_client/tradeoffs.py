"""Compare already verified final measurements without choosing metric weights."""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from decimal import Decimal, localcontext
from itertools import groupby

_MAXIMIZE = ("WS", "HOLD_WS", "TNS", "HOLD_TNS")
_MINIMIZE = ("POWER_TOTAL", "AREA")


def _gains(left, right):
    return [k for k in _MAXIMIZE if left[k] > right[k]] + [
        k for k in _MINIMIZE if left[k] < right[k]
    ]


def _dominates(left, right):
    return (
        all(left[k] >= right[k] for k in _MAXIMIZE)
        and all(left[k] <= right[k] for k in _MINIMIZE)
        and any(left[k] != right[k] for k in (*_MAXIMIZE, *_MINIMIZE))
    )


def loss_budgets(value):
    if value is None:
        return ()
    if (
        not isinstance(value, str)
        or not value.isprintable()
        or len(value) > 2048
        or not all(
            re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,24})?", v.strip())
            for v in value.split(",")
        )
    ):
        raise ValueError(
            "expected comma-separated nonnegative decimal slack losses in ps"
        )
    return tuple(Decimal(v.strip()) for v in value.split(","))


def _fixed(value):
    return format(value.normalize(), "f")


def _power_steps(rows, base):
    """Find every breakpoint of the lowest-power curve, including new ties.

    One common loss budget for both signed worst slacks. Keep area and both
    TNS values at least as good as the reference, in their native directions.
    """

    def budget(row):
        return (
            max(
                Decimal(0),
                *(
                    Decimal(str(base[k])) - Decimal(str(row["values"][k]))
                    for k in ("WS", "HOLD_WS")
                ),
            )
            * 1000
        )

    ordered = sorted(
        (
            row
            for row in rows
            if row["values"]["POWER_TOTAL"] < base["POWER_TOTAL"]
            and not set(row["worse"]).intersection(("TNS", "HOLD_TNS", "AREA"))
        ),
        key=budget,
    )
    best = base["POWER_TOTAL"]
    ties = []
    for bound, group in groupby(ordered, key=budget):
        previous = len(ties)
        changed = False
        for row in group:
            value = row["values"]["POWER_TOTAL"]
            if value < best:
                best, ties, changed = value, [], True
            if value == best:
                ties.append(row["run_id"])
        if changed or len(ties) > previous:
            saved = Decimal(str(base["POWER_TOTAL"])) - Decimal(str(best))
            yield dict(
                loss_ps=_fixed(bound),
                power_w=best,
                saving_uw=_fixed(saved * 1000000),
                runs=list(ties),
            )


def tradeoff_answer(base, rows, budgets):
    """Retain every eligible run, including equal measurements and witnesses."""
    frontier = []
    for row in rows:
        values = row["values"]
        row["better"] = _gains(values, base)
        row["worse"] = _gains(base, values)
        row["dominated_by"] = next(
            (other["run_id"] for other in rows if _dominates(other["values"], values)),
            None,
        )
        if row["dominated_by"] is None:
            frontier.append(row["run_id"])
    with localcontext() as ctx:
        # Keep thresholds exact through ps conversion, even next to a boundary.
        ctx.prec = 700
        steps = list(_power_steps(rows, base))
        bounds = [Decimal(step["loss_ps"]) for step in steps]
        choices = []
        for loss in budgets:
            idx = bisect_right(bounds, loss) - 1
            match = (
                steps[idx] if idx >= 0 else dict(power_w=None, saving_uw=None, runs=[])
            )
            choices.append(
                dict(
                    loss_ps=_fixed(loss),
                    power_w=match["power_w"],
                    saving_uw=match["saving_uw"],
                    runs=list(match["runs"]),
                )
            )
    return dict(
        baseline=base,
        maximize=list(_MAXIMIZE),
        minimize=list(_MINIMIZE),
        rows=rows,
        frontier=frontier,
        power_steps=steps,
        choices=choices,
    )


def describe_tradeoffs(report, header):
    if report["status"] != "available":
        missing = "、".join(x["run_id"] for x in report["unavailable"])
        return header + f"。{missing} 证据不完整，无法判断全组取舍。"
    answer = report["answer"]
    lines = [header + f"，符合条件 {report['matched']} 个。"]
    if not answer["rows"]:
        lines.append("没有符合条件的候选。")
    else:
        lines.append(
            "综合六项指标，处在帕累托前沿的候选有 "
            + "、".join(answer["frontier"])
            + "。基线不参与排名。"
        )
        steps = answer["power_steps"]
        lines.append(
            "以下比较要求面积、setup TNS 和 hold TNS 均不变差，且功耗低于基线。两项最差裕量分别受同一个损失上限约束。"
        )
        if not steps:
            lines.append("没有符合上述要求的候选。")
        elif not answer["choices"] and steps[0]["loss_ps"] != "0":
            lines.append("两项裕量均不退让时，没有比基线省电的候选。")
        for step in answer["choices"] or steps:
            label = f"最多损失 {step['loss_ps']} ps"
            names = "、".join(step["runs"])
            if not names:
                lines.append(f"{label} 时，没有满足条件的降功耗候选。")
            else:
                lines.append(
                    f"{label} 时，{names} 功耗最低，为 {step['power_w']} W，比基线节省 {step['saving_uw']} µW。"
                )
        # A budget follow-up already has the full review in its JSON proof.
        # Avoid repeating all six deltas for every run in the readout.
        details = [] if answer["choices"] else answer["rows"]
        for row in details:
            delta = row["delta"]

            def changes(keys):
                return "、".join(f"{k} {delta[k]:+} {report['units'][k]}" for k in keys)

            items = []
            if row["better"]:
                items.append("改善 " + changes(row["better"]))
            if row["worse"]:
                items.append("退化 " + changes(row["worse"]))
            if not items:
                items.append("六项与基线相同")
            if row["dominated_by"] is not None:
                items.append(f"{row['dominated_by']} 各项均不差且至少一项更好")
            lines.append(row["run_id"] + " 与基线相比，" + "，".join(items) + "。")
    if "checks" in answer:
        lines.append("以下条件对筛选范围内所有候选分别判断，不受省电门槛或前沿限制。")
        for item in answer["checks"]:
            question = json.dumps(item["question"], ensure_ascii=False)
            if item["status"] != "available":
                lines.append(f"{question} 待核对。")
            else:
                matches = "、".join(item["matches"]) or "无"
                rule = f"（{item['expression']}）" if item.get("expression") else ""
                lines.append(f"{question}{rule} 满足条件的候选为{matches}。")
    lines.append("这里只比较实测值，不推断原因。独立验证和采用仍需另行判断。")
    return "\n".join(lines)
