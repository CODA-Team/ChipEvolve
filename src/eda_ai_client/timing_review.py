"""Produce a negative-slack worksheet from verified stored and directed evidence."""

import math
import re
from decimal import Decimal

from .client import EdaAiError
from .facts import verify_facts

_TERMINAL = {"failed", "cancelled", "timed_out", "lost"}


def _require(ok):
    if not ok:
        raise EdaAiError("inconsistent timing review evidence")


def _finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def _locator(ref, sample):
    _require(
        type(ref["path_index"]) is int
        and ref["path_index"] >= 0
        and sum(s["artifact_id"] == ref["artifact_id"] for s in sample["sources"]) == 1
    )


def _sample(record):
    run, before, after, check = (record[k] for k in ("run", "before", "after", "check"))
    a, b = record["scopes"]
    _require(
        record["version"] == 1
        and check in ("both", "hold", "setup")
        and a["run_id"] == b["run_id"] == run
        and a["stage"] == before
        and b["stage"] == after
    )
    packet = record["stored"]
    query = dict(
        task="timing_regressions", coverage="negative", to=b["snapshot_id"], check=check
    )
    verify_facts(packet, a["snapshot_id"], query)
    data = packet["data"]
    _require(data["scope"] == a)
    if packet["missing"]:
        raise EdaAiError(
            "incomplete stored comparison: " + ", ".join(packet["missing"])
        )
    proof = data["proof"]
    left, right = proof["before.sample"], proof["after.sample"]
    _require(left["snapshot"] == a and right["snapshot"] == b)
    context = proof["before.inputs"]["conditions"]
    rows, targets = [], []
    if "negative_pairs" not in right:
        raise EdaAiError("timing review requires negative pairs from Data Foundation")
    for kind in ("setup", "hold"):
        if kind not in data["answer"]["checks"]:
            continue
        stats = data["answer"]["checks"][kind]
        pairs = right["negative_pairs"][kind]
        gaps = right["negative_gaps"][kind]
        _require(
            len(pairs) + len(gaps) == stats["after"]["negative"]
            and sum(r["before_ps"] >= 0 for r in pairs) == stats["newly_negative"]
        )
        for source, entries in (("stored", pairs), ("missing", gaps)):
            for entry in entries:
                row = dict(entry, source=source)
                _require(
                    row["check"] == kind
                    and _finite(row["slack_ps"])
                    and row["slack_ps"] < 0
                    and row["path_type"] == ("max" if kind == "setup" else "min")
                    and all(
                        isinstance(row[k], str) and row[k].strip()
                        for k in (
                            "path_id",
                            "startpoint",
                            "endpoint",
                            "analysis",
                            "corner",
                            "group",
                            "source_clock",
                            "target_clock",
                            "source_clock_edge",
                            "target_clock_edge",
                        )
                    )
                )
                _locator(row["report"], right)
                if source == "stored":
                    _require(_finite(row["before_ps"]) and bool(row["before_path_id"]))
                    _locator(row["before_report"], left)
                else:
                    _require("before_ps" not in row)
                    if row["reason"] == "absent_endpoints":
                        if all(row[k] == context[k] for k in ("analysis", "corner")):
                            targets.append(row)
                        else:
                            row["reason"] = "different_context"
                rows.append(row)
    _require(len({r["path_id"] for r in rows}) == len(rows))
    return data, rows, targets


def _ticket(record, data):
    submit = record["submission"]
    ticket = submit["data"]["ticket"]
    _require(
        submit["contract_version"] == "0.2"
        and submit["tool"] == "timing_gaps"
        and submit["scope"] == data["scope"] == submit["data"]["scope"]
        and submit["status"] == "available"
        and submit["missing"] == []
        and ticket["snapshot_id"]
        == data["snapshot_id"]
        == submit["data"]["snapshot_id"]
        and re.fullmatch("[A-Za-z0-9_-]{1,128}", ticket["run_id"])
        and re.fullmatch("[a-f0-9]{64}", ticket["request_sha256"])
        and ticket
        == dict(
            request(record),
            snapshot_id=data["snapshot_id"],
            run_id=ticket["run_id"],
            request_sha256=ticket["request_sha256"],
        )
    )
    return ticket


def request(record):
    data = record["stored"]["data"]
    return dict(
        request_id=record["request_id"],
        receipt=data["receipt"],
        to=data["selectors"]["to"],
        check=record["check"],
    )


def _apply(packet, data, targets, ticket):
    job = packet["data"]
    _require(
        packet["contract_version"] == "0.2"
        and packet["tool"] == "timing_gaps"
        and packet["scope"] == data["scope"] == job["scope"]
        and all(job[k] == v for k, v in ticket.items())
    )
    state = job["execution_status"]
    if state != "succeeded":
        _require(
            isinstance(state, str)
            and state
            and packet["status"] == "partial"
            and packet["missing"] == ["baselines"]
            and "baselines" not in job
        )
        return "failed" if state in _TERMINAL else "pending"
    (ref,) = packet["evidence"]
    _require(
        ref["kind"] == "analysis_report"
        and ref["run_id"] == ticket["run_id"]
        and ref["store_key"] == "reports/timing_pairs.json"
        and ref["metadata"]["report"] == "timing_pairs"
        and isinstance(ref["artifact_id"], str)
        and ref["artifact_id"].strip()
        and re.fullmatch("[a-f0-9]{64}", ref["sha256"])
        and type(ref["size_bytes"]) is int
        and ref["size_bytes"] > 0
    )
    missing = []
    _require(len(job["baselines"]) == len(targets))
    for i, (row, r) in enumerate(zip(targets, job["baselines"])):
        _require(r["path_id"] == row["path_id"] and r["json_pointer"] == f"/{i}/1")
        row["before_report"] = dict(
            artifact_id=ref["artifact_id"], json_pointer=r["json_pointer"]
        )
        if "reason" in r:
            _require(
                r["reason"]
                in (
                    "unresolved_pin",
                    "ambiguous_report",
                    "no_reported_path",
                    "different_context",
                )
                and set(r) == {"path_id", "reason", "json_pointer"}
            )
            missing.append(row["path_id"])
            row["reason"] = r["reason"]
            continue
        _require(
            all(_finite(r[k]) for k in ("slack_ps", "arrival_ps", "required_ps"))
            and type(r["point_count"]) is int
            and r["point_count"] >= 2
        )
        row.pop("reason")
        row.update(
            source="directed",
            before_ps=r["slack_ps"],
            before_arrival_ps=r["arrival_ps"],
            before_required_ps=r["required_ps"],
        )
    _require(
        packet["missing"] == missing
        and packet["status"] == ("partial" if missing else "available")
    )
    return "succeeded"


def _summary(kind, rows):
    selected = [r for r in rows if r["check"] == kind]
    known = [r for r in selected if "before_ps" in r]
    new = [r for r in known if r["newly_negative"]]
    worst = min(known, key=lambda r: r["delta_ps"], default=None)
    return dict(
        negative=len(selected),
        stored=sum(r["source"] == "stored" for r in known),
        directed=sum(r["source"] == "directed" for r in known),
        unresolved=len(selected) - len(known),
        newly_negative=len(new),
        already_negative=len(known) - len(new),
        worsened=sum(r["delta_ps"] < 0 for r in known),
        improved=sum(r["delta_ps"] > 0 for r in known),
        unchanged=sum(r["delta_ps"] == 0 for r in known),
        worst_new=new[0]["path_id"] if new else None,
        min_change=dict(path_id=worst["path_id"], delta_ps=worst["delta_ps"])
        if worst
        else None,
    )


def review(record):
    data, rows, targets = _sample(record)
    state = "stored"
    if "request_id" in record:
        _require(targets and re.fullmatch("[a-f0-9]{32}", record["request_id"]))
        state = "prepared"
    if "submission" in record:
        ticket = _ticket(record, data)
        state = "pending"
        if "result" in record:
            state = _apply(record["result"], data, targets, ticket)
    else:
        _require("result" not in record)
    rows.sort(key=lambda r: (r["check"], r["slack_ps"], r["path_id"]))
    for row in rows:
        if "before_ps" in row:
            delta = float(
                Decimal(str(row["slack_ps"])) - Decimal(str(row["before_ps"]))
            )
            _require(_finite(delta))
            row.update(delta_ps=delta, newly_negative=row["before_ps"] >= 0)
    counts = {k: _summary(k, rows) for k in data["answer"]["checks"]}
    summary = dict(
        run=record["run"],
        before=record["before"],
        after=record["after"],
        execution=state,
        eligible=len(targets),
        checks=counts,
        changed_conditions=data["answer"]["changed_conditions"],
        domain="negative target samples only, after minus before in ps, no causal inference",
    )
    return dict(summary=summary, rows=rows)


def _loss_lines(focus):
    seen = set()
    for label, name in (
        ("新转负中目标裕量最低", "worst_new"),
        ("裕量降幅最大", "largest_loss"),
    ):
        pid = focus[name]
        if pid is None:
            continue
        row = focus["paths"][pid]
        if pid in seen:
            yield "该条也是降幅最大的一条。"
            continue
        seen.add(pid)
        b = row["breakdown"]
        d = b["delta_ps"]
        terms = b["slack_contributions_ps"]
        source = "补查" if row["source"] == "directed" else "存档"
        yield (
            f"{label}的路径 {pid}（{source}基线），"
            f"{row['startpoint']} → {row['endpoint']}。"
            f"裕量 {b['before_ps']:.9g} → {b['after_ps']:.9g} ps，变化 {d['slack']:+.9g} ps。"
            f"各项对裕量的贡献（ps）为要求时间 {terms['required']:+.9g}，首点 {terms['first']:+.9g}，"
            f"单元 {terms['cell']:+.9g}，连线 {terms['wire']:+.9g}，到达余差 {terms['arrival_residual']:+.9g}，"
            f"裕量余差 {terms['slack_residual']:+.9g}。"
        )
        if not b["same_pin_sequence"]:
            yield "内部引脚序列已变。"
        seg = b["most_adverse_segment"]
        if seg:
            kind = "单元" if seg["kind"] == "cell" else "连线"
            yield (
                f"可唯一配对的共有段中，最不利的{kind}段为 "
                f"{seg['from_pin']} → {seg['to_pin']}，增量变化 {seg['increment_change_ps']:+.9g} ps。"
            )


def timing_brief(summary: dict) -> str:
    """Deliver counts directly. Keep execution identity and all source references in the file."""
    parts = [f"{summary['before']} → {summary['after']}，仅统计目标阶段负裕量样本。"]
    for kind, totals in summary["checks"].items():
        if totals["unresolved"]:
            parts.append("以下分类和排名仅含基线已知的样本，新转负数为下限。")
        parts.append(
            f"{kind} 共 {totals['negative']} 条，新转负 {totals['newly_negative']}，"
            f"原已为负 {totals['already_negative']}，待查 {totals['unresolved']}，"
            f"共 {totals['directed']} 条使用补查基线。"
        )
        if "breakdown" in summary:
            parts.extend(_loss_lines(summary["breakdown"][kind]))
    if "breakdown" in summary and not summary["changed_conditions"]:
        parts.append("分解只说明数值构成，未验证物理原因。")
    if summary["execution"] in ("pending", "failed", "prepared"):
        parts.append(
            {
                "pending": "补查中。",
                "failed": "补查失败。",
                "prepared": "待确认提交结果。",
            }[summary["execution"]]
        )
    if summary["changed_conditions"]:
        parts.append("分析条件有变化，不能据此归因。")
    return "".join(parts)


COUNT_FIELDS = (
    "negative",
    "newly_negative",
    "already_negative",
    "unresolved",
    "stored",
    "directed",
    "worsened",
    "improved",
    "unchanged",
)


def timing_counts(
    summary: dict, columns=("newly_negative", "already_negative", "unresolved")
) -> list[list[int]]:
    """Exact counts from a review, one row per requested check in setup then hold order."""
    if (
        not isinstance(columns, (list, tuple))
        or not columns
        or any(k not in COUNT_FIELDS for k in columns)
        or len(set(columns)) != len(columns)
    ):
        raise ValueError("select distinct timing counts")
    return [
        [summary["checks"][check][k] for k in columns]
        for check in ("setup", "hold")
        if check in summary["checks"]
    ]
