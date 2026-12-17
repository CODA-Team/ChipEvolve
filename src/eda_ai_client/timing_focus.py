"""Rank negative target samples without handing analysis rows to a model."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from decimal import Decimal, localcontext
from typing import Any

_COUNT = r"[1-9][0-9]{0,8}"
_PS = r"(?:0|[1-9][0-9]*)(?:[.][0-9]+)?"
_SHORT = re.compile(
    rf"(setup|hold) (all|new|old) (slack|loss|cell|wire|required|(?:shared|cover)(?:-cell|-wire)?) ({_COUNT})(?: ({_PS}))?"
)
# A selection is valid only if all of its slots and all surrounding words
# match. Optional explanations, different populations and causality stay open.
_GROUP = {
    "全部": "all",
    "所有": "all",
    "新转负": "new",
    "新增": "new",
    "原有": "old",
    "持续": "old",
    "all": "all",
    "new": "new",
    "persistent": "old",
}
_FIELD = {
    "目标裕量最差": "slack",
    "负裕量幅度最大": "slack",
    "worst target slack": "slack",
    "裕量降幅最大": "loss",
    "裕量损失最大": "loss",
    "largest slack drop": "loss",
    "largest slack loss": "loss",
    "单元项损失最大": "cell",
    "连线项损失最大": "wire",
    "要求时间项损失最大": "required",
    "largest adverse cell contribution": "cell",
    "largest adverse wire contribution": "wire",
    "largest adverse required time contribution": "required",
}
_CHECK = r"(?P<check>setup|hold|建立(?:时间)?|设置|保持(?:时间)?)"
_SHARED_CN = re.compile(
    rf"(?:请)?{_CHECK}(全部|所有|新转负|新增|原有|持续)退化违例(?:路径)?中[，,]?"
    rf"(?:列出|给出)?覆盖路径最多的前({_COUNT})个重复不利(单元段|连线段|段)"
    rf"(?:[，,]每条路径(?:上)?(?:的)?损失至少({_PS})ps)?"
)
_COVER_CN = re.compile(
    rf"(?:请)?{_CHECK}(全部|所有|新转负|新增|原有|持续)退化违例(?:路径)?中[，,]?"
    rf"(?:请)?最多(?:选|选取|检查)({_COUNT})个重复(?:不利)?(单元段|连线段|段)"
    rf"[，,]?(?:尽量覆盖更多|尽可能多地覆盖)(?:条)?不同路径"
    rf"(?:[，,]每条路径(?:上)?(?:的)?损失至少({_PS})ps)?"
)
_COVER_EN = re.compile(
    rf"(?:among|for) (all|new|persistent) worsening (setup|hold) violations,? "
    rf"(?:choose|select|pick) up to ({_COUNT}) repeated (?:(cell|wire) )?segments? "
    rf"to cover as many distinct paths as possible(?:,? (?:with )?at least ({_PS}) ps loss per path)?"
)
_CN_TOP = rf"前(?P<count>{_COUNT})条(?:路径)?"
_TRAIL = rf"(?:[，,](?:且)?(?:要求)?(?:该)?(?:数值)?(?:的)?(?:幅度|绝对值)?(?:需)?(?:至少为?|不低于)(?P<minimum>{_PS})ps)?"
_CN = re.compile(
    rf"(?:请)?{_CHECK}(?P<group>全部|所有|新转负|新增|原有|持续)"
    rf"(?:违例路径|负裕量路径|违例)(?:中|里)?[，,]?(?:请)?(?:列出|给出|取)?"
    rf"(?P<metric>[一-鿿]+?)的?{_CN_TOP}{_TRAIL}"
)
_EN = re.compile(
    rf"(?:please )?(?:(?:list|give|show) (?:me )?)?(?:the )?top (?P<count>{_COUNT}) "
    r"(?P<group>all|new|persistent) (?P<check>setup|hold) (?:violations|violating paths) "
    rf"(?:by|with the) (?P<metric>[a-z ]+?)(?:,? (?:magnitude )?at least (?P<minimum>{_PS}) ps)?"
)
# Each field must occur exactly once. Consume complete domain phrases in any
# order. Unknown qualifiers and unbound numbers are never discarded.
_CN_CHECK = {"设置": "setup", "建立": "setup", "保持": "hold"}
_NUMBER = "一二三四五六七八九十"
_S = r"(?:松弛(?:量|度)?|裕量|slack)"
_V = r"(?:违例|违规|违反项?)"
_BASE = r"(?:基线|基准)"
_NEW = rf"(?:（{_BASE}{_S}非负）|\(baseline slack (?:nonnegative|≥ *0|>= *0)\)|with baseline slack nonnegative)"
_ADVERSE = r"(?:largest |biggest |worst )?adverse slack contribution (?:of|from) "
_CELL = rf"(?:的最大负面{_S}贡献|的(?:不利|不良|最差){_S}贡献|带来的最差{_S}贡献|对负{_S}贡献最大)"
# Keep operators inside their clauses. In particular, a numeric threshold
# without an inclusive comparison is not a request for a minimum.
_TERMS = (
    ("setup", r"setup|建立(?:时间)?|设置(?!为)"),
    ("hold", r"hold|保持(?:时间)?"),
    (
        "new",
        rf"new violations(?: only)?(?: {_NEW})?|(?:新增|新转负|新出现的|新){_V}项?(?:路径)?仅?(?:的情况下)?(?:{_NEW})?",
    ),
    (
        "old",
        rf"violations (?:are )?already present in the baseline(?: only)?|violations from the baseline|(?:已存在的{_BASE}|{_BASE}中已(?:有|存在)的?){_V}项?(?:路径)?",
    ),
    (
        "all",
        rf"all target violations|(?:所有|全部)目标{_V}项?|目标{_V}全部(?:纳入|选中)",
    ),
    (
        "loss",
        rf"(?:largest |biggest |worst )?(?:overall )?(?:drop in slack|slack (?:drop|loss))|(?:整体)?{_S}(?:最大)?(?:下降(?:幅度|程度)?|降幅|损失)(?:最大)?",
    ),
    (
        "slack",
        rf"(?:largest |biggest )?target negative slack magnitude|worst target slack|(?:最大)?目标负{_S}(?:绝对值|幅度|最大)|目标{_S}最差",
    ),
    ("cell", rf"{_ADVERSE}cell delays|单元延迟{_CELL}|单元项损失最大"),
    (
        "wire",
        rf"{_ADVERSE}(?:wire|net) delays|(?:连线|线网|导线|线|wire)延迟{_CELL}|连线项损失最大",
    ),
    (
        "required",
        rf"{_ADVERSE}the required-time term|(?:所需|要求)时间项{_CELL}|要求时间项损失最大",
    ),
)
_FIELDS = {
    "setup": "check",
    "hold": "check",
    "all": "group",
    "new": "group",
    "old": "group",
}
_TERMS = tuple(
    (re.compile(pattern), _FIELDS.get(key, "metric"), key) for key, pattern in _TERMS
)
_TOP = re.compile(
    rf"(?:top *|(?:with a )?count(?: of | *= *| )|showing |数量(?:为|=)|共|前)({_COUNT}|[一二三四五六七八九十])(?:条(?:路径)?| (?:ranked )?paths)?"
)
_MINIMUM = re.compile(
    rf"(?:magnitude *(?:≥|>=) *|(?:requiring that magnitude to be )?at least |(?:a )?minimum adverse magnitude (?:of )?|"
    rf"(?:要求)?(?:该)?(?:数值)?(?:的)?(?:绝对值|幅度|降幅)?(?:需)?(?:至少为?|不低于)|最小(?:不利|不良)幅度为)({_PS}) *ps"
)
_NO_LIMIT = re.compile(
    r"no minimum adverse magnitude(?: in ps)?|不考虑(?:ps中的)?最小不利幅度|"
    r"不设不良幅度最小值（单位：ps）|无需设定最小不利幅度|最小不利幅度（ps）=none"
)
_LINK = re.compile(
    r"[ ,，、.:：?？。]+|"
    r"(?:please|provide|the|exactly (?:desired )?ranked paths|ranked paths|"
    r"ranked by|ranked|ordered by|worst first|first|\(worst first\)|paths|"
    r"based on|from the current comparison|within|considering|where|showing|"
    r"checks?|in population|only|list|what are|by|with|and|for)(?![a-z])|"
    r"sta工程师|检查类型为|检查=?|群体=|当前比较(?:中|结果)?|提供|精确的?|所需排名的路径|"
    r"已排序路径|所需排名路径|排名路径|严格符合|根据|设为|设置为|"
    r"从(?:大到小|高到低|最差到最好|最差开始|最坏到最好)|排序|排列|排名|"
    r"对于|在|中|里|仅(?:考虑|包含)?|的情况下|列出|给出|路径|按|请|且|是什么|的"
)


# Coverage is a decision, not a top-N selection. Require explicit, inclusive
# bounds for both path count and individual penalties. Never infer a minimum
# from a bare path count, an aggregate penalty, or a scoped subset.
_COVERAGE = re.compile(
    rf"(setup|hold) (all|new|old) (shared(?:-wire|-cell)?) (?:>=|≥)({_COUNT}) ({_PS})"
)
_COHORT = r"(?P<group>全部|所有|新转负|新增|原有|持续)"
_SCOPE_CN = (
    rf"(?:请)?(?:检查|考虑|只查)?{_COHORT}(?:进一步)?(?:退化|恶化)的?{_CHECK}违例"
    r"(?:路径)?(?:中|里)?[，,。]?"
)
_PENALTY_CN = (
    r"(?:各|分别|每条(?:路径)?(?:都)?)"
    rf"(?:(?P<effect>造成|带来)|损失|拖累)(?:裕量)?(?:至少|不小于|不低于)(?P<minimum>{_PS})ps"
    r"(?(effect)的?(?:不利贡献|裕量损失|损失))"
)
_DECISION_CN = re.compile(
    _SCOPE_CN
    + r"(?:是否有|有没有|是否存在|能否找到)(?:同一|一)(?P<metric>个单元段|个连线段|段连线|段)"
    + rf"[，,]?(?:在|使)(?:至少|不少于)(?P<count>{_COUNT})条(?:路径)?(?:上|的裕量)?"
    + _PENALTY_CN
    + r"(?:吗)?"
)
# Both word orders must bind the loss explicitly to individual paths.
_EN_POPULATION = (
    r"(?P<group>all|new|persistent) (?P<worse>worsening )?"
    r"(?P<check>setup|hold) (?:violations|failures)"
)
_EN_SEGMENT = r"(?:any one|any|one|a single|a) (?P<metric>segment|wire segment|cell segment|wire|cell arc)"
_EN_HITS = rf"(?:at least (?P<count>{_COUNT})|(?P<more>{_COUNT}) or more) paths"
_EN_LOSS = rf"at least (?P<minimum>{_PS}) *ps"
_DECISION_EN = tuple(
    re.compile(
        r"(?:across|among|for) "
        + _EN_POPULATION
        + r",? "
        + subject
        + _EN_SEGMENT
        + predicate
        + _EN_LOSS
        + effect
        + r" (?:each on|per path on|on each of) "
        + _EN_HITS
    )
    for subject, predicate, effect in (
        ("does ", r" (?:cost|reduce slack by) ", ""),
        ("find whether ", r" (?:costs|reduces slack by) ", ""),
        ("is there ", r" that (?:costs|reduces slack by) ", ""),
        ("is there ", " with ", " adverse effect"),
    )
)
_SEGMENT = {
    "段": "shared",
    "个单元段": "shared-cell",
    "个连线段": "shared-wire",
    "段连线": "shared-wire",
    "segment": "shared",
    "cell segment": "shared-cell",
    "cell arc": "shared-cell",
    "wire": "shared-wire",
    "wire segment": "shared-wire",
}


def _decision(text):
    if m := _COVERAGE.fullmatch(text):
        check, group, metric, count, minimum = m.groups()
    else:
        text = re.sub(r"[?？。.]$", "", text)
        for pattern in _DECISION_EN:
            if m := pattern.fullmatch(text):
                break
        if m and not m["worse"] and m["group"] != "new":
            return None
        if not m:
            text = re.sub(r"(?<=[一-鿿，。]) | (?=[一-鿿，。])| (?=ps)", "", text)
            m = _DECISION_CN.fullmatch(text)
        if not m:
            return None
        check = _CN_CHECK.get(m["check"].removesuffix("时间"), m["check"])
        group, metric = _GROUP[m["group"]], _SEGMENT[m["metric"]]
        count, minimum = m["count"] or m.groupdict()["more"], m["minimum"]
    if int(count) < 2:
        return None
    return dict(
        check=check,
        population=group,
        metric=metric,
        limit=1,
        min_ps=minimum,
        min_paths=int(count),
    )


def _words(text):
    text = re.sub(r"[?？。.]$", "", text)
    if re.search("[一-鿿]", text):
        text = re.sub(r"(?<=[一-鿿，,（]) | (?=[一-鿿，,）])| (?=ps$)", "", text)
    if m := _COVER_EN.fullmatch(text):
        group, check, count, kind, minimum = m.groups()
        metric = "cover-" + kind if kind else "cover"
        return check, _GROUP[group], metric, count, minimum
    if m := _COVER_CN.fullmatch(text):
        check, group, count, segment, minimum = m.groups()
        metric = {"段": "cover", "单元段": "cover-cell", "连线段": "cover-wire"}
        return (
            _CN_CHECK.get(check.removesuffix("时间"), check),
            _GROUP[group],
            metric[segment],
            count,
            minimum,
        )
    if m := _SHARED_CN.fullmatch(text):
        check, group, count, segment, minimum = m.groups()
        metric = {"段": "shared", "单元段": "shared-cell", "连线段": "shared-wire"}
        return (
            _CN_CHECK.get(check.removesuffix("时间"), check),
            _GROUP[group],
            metric[segment],
            count,
            minimum,
        )
    # Short phrases do not require a separate scope clause.
    if m := _CN.fullmatch(text):
        check, group, metric, count, minimum = m.groups()
        if metric not in _FIELD:
            return None
        return (
            _CN_CHECK.get(check.removesuffix("时间"), check),
            _GROUP[group],
            _FIELD[metric],
            count,
            minimum,
        )
    if m := _EN.fullmatch(text):
        count, group, check, metric, minimum = m.groups()
        if metric not in _FIELD:
            return None
        return check, _GROUP[group], _FIELD[metric], count, minimum
    text = re.sub(
        rf"新出现的(建立时间|设置|保持时间|setup|hold|建立|保持)({_V})",
        r"\1新出现的\2",
        text,
    )
    text = re.sub(
        r"(setup|hold|建立|保持)(?: violations|违例|违规)(?=[.。；,，]|$)", r"\1", text
    )
    pos = 0
    fields = {}
    while pos < len(text):
        if m := _TOP.match(text, pos):
            key, value = "count", m[1]
            if len(value) == 1 and value in _NUMBER:
                value = str(_NUMBER.index(value) + 1)
        elif m := _MINIMUM.match(text, pos):
            key, value = "minimum", m[1]
        elif m := _NO_LIMIT.match(text, pos):
            key, value = "minimum", None
        else:
            for pattern, key, value in _TERMS:
                if m := pattern.match(text, pos):
                    break
            else:
                if m := _LINK.match(text, pos):
                    pos = m.end()
                    continue
                return None
        if key in fields:
            return None
        fields[key] = value
        pos = m.end()
    if not fields.keys() >= {"check", "group", "metric", "count"}:
        return None
    return (
        fields["check"],
        fields["group"],
        fields["metric"],
        fields["count"],
        fields.get("minimum"),
    )


def compile_timing_focus(question: str) -> dict[str, Any] | None:
    """Require the whole question and explicit ranking or coverage bounds."""
    if (
        not isinstance(question, str)
        or not 0 < len(question) <= 512
        or not question.isprintable()
    ):
        return None
    text = re.sub(" +", " ", question.strip().lower())
    if decision := _decision(text):
        return decision
    if m := _SHORT.fullmatch(text):
        check, group, metric, count, minimum = m.groups()
    elif request := _words(text):
        check, group, metric, count, minimum = request
    else:
        return None
    return dict(
        check=check, population=group, metric=metric, limit=int(count), min_ps=minimum
    )


def _finite(x):
    if type(x) not in (int, float) or (type(x) is float and not math.isfinite(x)):
        raise ValueError("invalid timing measurement")
    return x


_CONTEXT = (
    "group",
    "corner",
    "analysis",
    "source_clock",
    "target_clock",
    "source_clock_edge",
    "target_clock_edge",
)
_KEY = ("from_pin", "to_pin", "kind")


def _ps(value):
    number = float(value)
    if not math.isfinite(number) or number >= 0:
        raise ValueError("out of range adverse contribution")
    return number


def _repeated(base, rows, index, minimum):
    if not isinstance(index, dict):
        raise ValueError("use explain_timing with segments=True")
    query = base["query"]
    operation, _, kind = query["metric"].partition("-")
    groups = defaultdict(dict)
    regressions = {}
    for row in rows:
        if _finite(row["delta_ps"]) >= 0:
            continue
        pid = row["path_id"]
        regressions[pid] = row["delta_ps"]
        if pid not in index:
            raise ValueError("missing segment evidence")
        context = tuple(row[k] for k in _CONTEXT)
        seen = set()
        for arc in index[pid]:
            key = tuple(arc[k] for k in _KEY) + context
            if (
                arc["kind"] not in ("wire", "cell")
                or not all(isinstance(x, str) and x.strip() for x in key)
                or key in seen
            ):
                raise ValueError("invalid or duplicate segment")
            seen.add(key)
            value = Decimal(arc["signed_ps"])
            _ps(value)
            if kind in ("", arc["kind"]) and value.copy_abs() >= minimum:
                groups[key][pid] = value

    with localcontext() as ctx:
        ctx.prec = 700
        ranked = sorted(
            (-len(hits), sum(hits.values()), key)
            for key, hits in groups.items()
            if len(hits) >= 2
        )
    extra = {}
    if operation == "cover":
        from .timing_cover import select

        assignments, extra = select(ranked, groups, regressions, query["limit"])
    else:
        assignments = dict.fromkeys(range(min(len(ranked), query["limit"])))
    segments = []
    for i, fresh in assignments.items():
        negative_count, total, key = ranked[i]
        hits = groups[key]
        segments.append(
            dict(
                zip(_KEY + _CONTEXT, key, strict=True),
                **(
                    dict(rank=i + 1, additional_paths=fresh)
                    if fresh is not None
                    else {}
                ),
                path_count=-negative_count,
                sum_signed_ps=_ps(total),
                paths=[
                    dict(path_id=pid, signed_ps=_ps(hits[pid])) for pid in sorted(hits)
                ],
            )
        )
    result = dict(
        base,
        status="available",
        **extra,
        regressions=len(regressions),
        matches=len(ranked),
        segments=segments,
    )
    if "min_paths" in query:
        result["meets"] = (
            bool(segments) and segments[0]["path_count"] >= query["min_paths"]
        )
    return result


def focus_timing(evidence: dict, question: str) -> dict[str, Any]:
    """Select from explain_timing output. The caller must first verify the review."""
    query = compile_timing_focus(question)
    if query is None:
        raise ValueError("expected a timing selection such as 'setup new loss 3'")
    kind = query["check"]
    summary = evidence["summary"]
    if kind not in summary["checks"]:
        raise ValueError("check is outside the timing review")
    counts = summary["checks"][kind]
    rows = [r for r in evidence["rows"] if r["check"] == kind]
    gaps = sum(r["source"] == "missing" for r in rows)
    if (
        type(counts["negative"]) is not int
        or type(counts["unresolved"]) is not int
        or any(
            r["source"] not in ("missing", "stored", "directed")
            or not isinstance(r["path_id"], str)
            or not r["path_id"]
            for r in rows
        )
        or len(rows) != counts["negative"]
        or gaps != counts["unresolved"]
        or len({r["path_id"] for r in rows}) != len(rows)
    ):
        raise ValueError("inconsistent timing sample counts")
    base = dict(
        query=query,
        negative=len(rows),
        unresolved=gaps,
    )
    group, metric = query["population"], query["metric"]
    needs_pair = group != "all" or metric != "slack"
    if gaps and needs_pair:
        return dict(base, status="needs_baseline")
    minimum = Decimal(query["min_ps"] or "0")
    cohort = []
    for row in rows:
        slack = _finite(row["slack_ps"])
        if slack >= 0:
            raise ValueError("expected negative target samples")
        if group != "all":
            is_new = _finite(row["before_ps"]) >= 0
            if row["newly_negative"] is not is_new:
                raise ValueError("unexpected violation cohort")
            if is_new != (group == "new"):
                continue
        cohort.append(row)
    if metric.startswith(("shared", "cover")):
        return _repeated(base, cohort, evidence.get("adverse_segments"), minimum)
    ranked = []
    for row in cohort:
        if metric == "slack":
            signed = row["slack_ps"]
        elif metric == "loss":
            signed = _finite(row["delta_ps"])
        else:
            signed = _finite(row["breakdown"]["slack_contributions_ps"][metric])
        if signed < 0 and Decimal(str(-signed)) >= minimum:
            ranked.append(dict(path_id=row["path_id"], signed_ps=signed))
    ranked.sort(key=lambda r: (r["signed_ps"], r["path_id"]))
    return dict(
        base, status="available", matches=len(ranked), paths=ranked[: query["limit"]]
    )
