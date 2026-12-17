"""Recognize complete distinct-path requests and optional numeric clauses."""

import re

from .timing_focus import _COUNT, _GROUP, _PS

_WORDS = "one two three four five six seven eight nine ten".split()
_NUMBERS = dict(zip(_WORDS, range(1, 11)))
_NUMBERS.update(zip("一二三四五六七八九十", range(1, 11)))
_NUMBERS["两"] = 2

# Full clauses carry the scope. In particular, seeing two check names and
# one number is insufficient to establish two independent budgets.
_BOTH = r"(?:setup|建立(?:时间)?)(?:和|与|、)(?:hold|保持(?:时间)?)"
_CHECK = rf"(?P<check>{_BOTH}|setup|hold|建立(?:时间)?|保持(?:时间)?)"
_GROUP_CN = r"(?P<group>全部|所有|全体|新增|新转负|原有)"
_WORSE = r"(?:裕量(?:进一步)?下降|(?:进一步)?(?:恶化|退化|变差))了?的?"
_SCOPE = (
    rf"(?:在|从|对于?|针对)?{_GROUP_CN}{_WORSE}{_CHECK}(?:违例|违规)(?:路径)?(?:中|里)?"
)
_RECUR = r"(?:重复(?:出现)?|反复出现)的?(?:不利|不良|负贡献|损失)(?P<kind>单元|连线)?段"
_N = rf"(?:{_COUNT}|[一二两三四五六七八九十])"
_QUOTA = (
    r"(?P<each>各自|各|分别|每类|每种检查|两类各自)?(?:请)?"
    r"(?:最多|至多|不超过)?(?:选取|选择|选|用|检查|查看|查|看|挑选|挑|限)?(?:最多|至多)?"
    rf"(?P<count>{_N})(?:和(?P<second>{_N}))?(?:个|处|段)"
)
_GOAL = (
    r"(?:(?:以|来|以便)?(?:(?:尽量|尽可能|最大限度地?)多?地?覆盖(?:更多)?|"
    r"(?:覆盖|想看)(?:尽量多|尽可能多|更多))的?不同(?:的)?路径|"
    r"尽量让不同路径都被(?:覆盖|看到)|让覆盖的路径去重后最多|"
    r"(?:最大化|尽量扩大)不同路径的?覆盖(?:范围|数)?|"
    r"让(?:涉及的)?不同路径(?:数)?尽可能多|让不同路径尽量多地被覆盖|"
    r"(?:按)?覆盖不同路径越多越好)"
)
_LOSS = rf"(?:，每条路径(?:上)?的?(?:裕量)?损失(?:至少|不低于)为?(?P<minimum>{_PS})ps)?"
_CN = tuple(
    re.compile(r"(?:请)?" + pattern + _LOSS)
    for pattern in (
        rf"{_SCOPE}，?(?:请)?(?:选择|选取|检查|查看|查找){_RECUR}[，。]?{_GOAL}",
        rf"{_SCOPE}，?{_QUOTA}{_RECUR}[，。]?{_GOAL}",
        rf"{_SCOPE}，?{_GOAL}，(?:用|使用)?{_QUOTA}{_RECUR}",
        rf"(?:看|在)?{_GROUP_CN}{_WORSE}违例(?:中|里)?，{_CHECK}{_QUOTA}(?:，选)?{_RECUR}[，。]?{_GOAL}",
        rf"{_CHECK}分开(?:检查|查|看)[。，]{_GROUP_CN}{_WORSE}违例(?:中|里)?，?{_QUOTA}{_RECUR}[，。]?{_GOAL}",
        rf"(?:只看|仅看)(?P<group>新转负|新增)的?(?:违例)?，{_CHECK}{_QUOTA}{_RECUR}[，。]?{_GOAL}",
        rf"把{_WORSE}{_GROUP_CN}违例都算上[。，]{_CHECK}{_QUOTA}{_RECUR}[，。]?{_GOAL}",
        rf"{_CHECK}的?{_GROUP_CN}{_WORSE}违例(?:中|里)?，?{_QUOTA}{_RECUR}[，。]?{_GOAL}",
    )
)

_EN_CHECK = r"(?P<check>(?:both )?setup and hold|setup|hold)"
_EN_GROUP = r"(?P<group>all|new|persistent)"
_EN_WORSE = r"(?:worsening|deteriorating)"
_EN_SCOPE = rf"{_EN_GROUP} {_EN_WORSE} {_EN_CHECK} violations"
_EN_SAMPLE = rf"{_EN_GROUP} (?:{_EN_WORSE} violations|violations (?:with worse slack|that lost slack))"
_EN_QUOTA = r"(?:up to |at most )?(?P<count>" + _COUNT + "|" + "|".join(_WORDS) + ")"
_EN_SEG = r"(?:recurring|repeated|shared) (?:adverse|harmful|loss) (?:timing )?(?:(?P<kind>wire|cell) )?segments?"
_EN_EACH = r"(?P<each> per check| for each check| in each check| each)?"
_EN_GOAL = (
    r"(?:(?:maximize|maximizing|maximum|widest) (?:distinct|unique) path coverage|"
    r"(?:maximize|maximizing) (?:distinct|unique) paths(?: covered)?|"
    r"(?:cover|reach) as many (?:distinct|unique|different) paths as possible|"
    r"cover the most (?:distinct|unique|different) paths)"
)
_EN_PICK = r"(?:please )?(?:choose|select|pick|use|find|identify|inspect)"
_EN_SUFFIX = rf"(?:,? (?:with )?at least (?P<minimum>{_PS}) ps loss per path from (?:the|each) segment)?"
_EN = tuple(
    re.compile(r"(?:please )?" + pattern + _EN_SUFFIX)
    for pattern in (
        rf"(?:among|for|from|across) {_EN_SCOPE},? {_EN_PICK} {_EN_SEG} (?:to |that )?{_EN_GOAL}",
        rf"{_EN_PICK} {_EN_SEG} (?:to |that )?{_EN_GOAL} (?:among|across|for|from) {_EN_SCOPE}",
        rf"(?:among|for|from|across) {_EN_SCOPE},? {_EN_PICK} {_EN_QUOTA} {_EN_SEG}{_EN_EACH}(?: to|,| for)? {_EN_GOAL}",
        rf"{_EN_PICK} {_EN_QUOTA} {_EN_SEG}{_EN_EACH}(?: to|,| for)? {_EN_GOAL} (?:among|across|for|from) {_EN_SCOPE}",
        rf"(?:among|for|from|across) {_EN_SCOPE},? {_EN_GOAL} (?:with|using) {_EN_QUOTA} {_EN_SEG}{_EN_EACH}",
        rf"{_EN_GOAL} (?:among|across|for|from) {_EN_SCOPE} (?:with|using) {_EN_QUOTA} {_EN_SEG}{_EN_EACH}",
        rf"(?:for|among) {_EN_SAMPLE},? {_EN_PICK} {_EN_QUOTA} {_EN_SEG}(?P<each> each) for {_EN_CHECK},? (?:to )?{_EN_GOAL}",
        rf"(?:for )?{_EN_CHECK},? {_EN_GOAL} (?:among|across) {_EN_SAMPLE} (?:with|using) {_EN_QUOTA} {_EN_SEG}{_EN_EACH}",
        rf"{_EN_CHECK}(?P<each> each) (?:get|have) (?:a budget of )?{_EN_QUOTA} {_EN_SEG}(?: to inspect)?[.,] {_EN_GOAL} (?:among|across) {_EN_SAMPLE}",
        rf"{_EN_PICK} {_EN_QUOTA} {_EN_SEG} for (?P<check>setup) and (?P<second>{_COUNT}|{'|'.join(_WORDS)}) for (?P<each>hold) to {_EN_GOAL} (?:among|across) {_EN_SAMPLE}",
    )
)
# A separate budget or filter can occur before or after the core request.
# Merge only disjoint fields. Repetition, even of an identical limit,
# might refer to a different population or apply to another operation.
_EN_CLAUSES = tuple(
    re.compile(p)
    for p in (
        rf"(?:limit: |limit to |cap: )?{_EN_QUOTA}(?: segments?)?(?P<each> per check| for each check| each)",
        rf"(?:limit: )?{_EN_QUOTA} for setup and (?P<second>{_COUNT}) for hold",
        r"(?:(?:only include |only )(?P<only>wires|cells)|(?P<restricted>wires|cells) only)",
        rf"(?:each path must lose at least (?P<effect>{_PS}) ps from the segment|at least (?P<minimum>{_PS}) ps loss (?:on each|per) path)",
    )
)
_CN_CLAUSES = tuple(
    re.compile(p)
    for p in (
        rf"(?:限制：)?(?P<each>每次检查|每个检查|每类|每项检查)(?:最多|至多|不超过)(?:选|检查)?(?P<count>{_N})(?:个|段|处)",
        rf"(?:限制：)?(?:setup|建立时间)(?:选|最多)(?P<count>{_N})段，(?:hold|保持时间)(?:选|最多)(?P<second>{_N})段",
        r"(?:仅限|只查|只看)(?P<only>连线|导线|单元)(?:段)?",
        rf"每条路径(?:必须)?(?:从该段中?)?(?:损失|裕量损失)至少(?P<minimum>{_PS})ps",
    )
)
_KINDS = {
    "单元": "cell",
    "连线": "wire",
    "导线": "wire",
    "wires": "wire",
    "cells": "cell",
}
_GROUPS = dict(_GROUP, 全体="all")

# In a handoff the contract often arrives in independent phrases. Match
# complete units of meaning (including the comparator and the noun it
# modifies) so the number of possible orders does not determine grammar size.
_EN_TARGET = r"(?:(?:both )?(?:setup and hold|hold and setup)|setup|hold)"
_EN_N = rf"(?P<count>{_COUNT}|{'|'.join(_WORDS)})"
_EN_PER = r"(?P<each>per check|for each check|in each check|each|per sample)"
_EN_INTRO = r"(?:please |we need to |we should |let['’]s )?"
_EN_LIMIT = (
    rf"{_EN_INTRO}(?:(?:staying )?within a budget of |with a budget of |with |using |"
    r"choose |select |pick |inspect |use |take |limit to )?"
    rf"(?:up to |at most |no more than |a maximum of |limited to ){_EN_N}"
)
_EN_PIECES = (
    (
        "scope",
        r"(?:scope: |(?:among|across|for|from|in|targeting|covering|focusing on|focus on) )?"
        rf"{_EN_GROUP} {_EN_WORSE} (?:(?P<check>{_EN_TARGET}) )?violations",
    ),
    ("checks", rf"(?:for|in|with|across) (?P<check>{_EN_TARGET})(?: checks?)?"),
    (
        "checks",
        r"in both the (?P<check>hold sample and the setup sample|setup sample and the hold sample)",
    ),
    (
        "segments",
        rf"{_EN_INTRO}(?:(?:focus on |from )?(?:choose|select|pick|inspect|use|find|check|"
        rf"identify|look at|look into|inspecting|checking) |from )?(?:the )?{_EN_SEG}",
    ),
    (
        "goal",
        rf"{_EN_INTRO}(?:to |for |ensure |ensuring (?:we )?|aim to |focus on |get the )?"
        rf"(?:{_EN_GOAL}|(?:maximize|maximizing) coverage of (?:distinct|unique) paths)",
    ),
    ("quota", rf"{_EN_LIMIT}(?: segments?)? {_EN_PER}"),
    ("quota", _EN_LIMIT),
    ("per", _EN_PER),
    (
        "filter",
        r"(?:(?:on |considering )?(?P<only>wires|cells) only|only (?:include )?(?P<restricted>wires|cells))",
    ),
    (
        "loss",
        rf"(?:with |each causing |causing )?at least (?P<minimum>{_PS}) ps loss per path(?: from (?:the|each) segment)?",
    ),
)
_CN_LIMIT = (
    r"(?:请)?(?P<each>各自|各|分别|每类|每种检查|每次检查|每个检查|每项检查|两类各自|每份|任一类)?"
    r"(?:都)?(?:(?:最多|至多|不超过|不能超过)(?:选取|选|查|检查|查看)?|(?:选取|选|检查|查看)(?:最多|至多))"
    rf"(?P<count>{_N})(?:个|处|段)"
)
_CN_PIECES = (
    (
        "scope",
        r"(?:请)?(?:检查|查看|在|从|对于?|针对|只考虑|范围是|范围：|只关注)?"
        rf"{_GROUP_CN}{_WORSE}(?:{_CHECK})?(?:违例|违规)(?:路径)?(?:中|里)?的?",
    ),
    (
        "checks",
        r"(?:分开考虑|重点关注|确保在|在|针对|只处理|专注于|检查|检查类型包括|涉及)?"
        rf"{_CHECK}(?:时序)?(?:检查|约束|违例|两份清单)?(?:中|里)?的?",
    ),
    (
        "segments",
        r"(?:请)?(?:选择|挑选|选取|选|检查|查看|查找|找出|只检查|查|让)?"
        r"(?:重复(?:出现)?|反复出现)的?(?:不利|不良|负贡献|损失)(?:时序)?(?P<kind>单元|连线)?段",
    ),
    (
        "goal",
        rf"(?:(?:确保|优先|请|要)?{_GOAL}|(?:确保|尽量|尽可能|优先)?"
        r"(?:覆盖|涵盖)(?:尽可能多的|尽量多的)不同(?:的)?路径|"
        r"(?:确保|优先)覆盖不同(?:的)?路径|以去重后的路径数尽量大为目标)",
    ),
    ("quota", _CN_LIMIT),
    ("filter", r"(?:仅限|只查|只看)(?P<only>连线|导线|单元)(?:段)?"),
    (
        "loss",
        rf"(?:确保)?每(?:条|个)路径(?:上)?(?:必须)?(?:从该段中?)?(?:损失|失去|裕量损失)(?:至少|不低于)(?P<minimum>{_PS})ps",
    ),
)


def _pieces(productions, boundary):
    return tuple(
        (key, re.compile(f"(?:{expr}){boundary}")) for key, expr in productions
    )


_HANDOFF_EN = _pieces(_EN_PIECES, r"(?=[ .,]|$)")
_HANDOFF_CN = _pieces(_CN_PIECES, "")
_JOIN_EN = re.compile(r"(?:[.,] | )(?:and |while |then )?")
_JOIN_CN = re.compile(r"[。，]?(?:并且|并)?")


def _handoff(text, chinese):
    pieces, join = (_HANDOFF_CN, _JOIN_CN) if chinese else (_HANDOFF_EN, _JOIN_EN)
    order = []
    clauses = []
    pos = 0
    while pos < len(text):
        for key, pattern in pieces:
            if m := pattern.match(text, pos):
                if key in order:
                    return []
                order.append(key)
                clauses.append(m)
                pos = m.end()
                break
        else:
            return []
        if pos < len(text):
            link = join.match(text, pos)
            if not link or link.end() == len(text):
                return []
            pos = link.end()
    if not {"segments", "goal", "scope", "quota"} <= set(order):
        return []
    # A bare count cannot refer to an arbitrary object elsewhere in the
    # message. Without a per-check qualifier, require the adjacent segment.
    i = order.index("quota")
    if not chinese and not clauses[i].groupdict().get("each"):
        if order[i + 1 : i + 2] != ["segments"]:
            return []
        if "per" in order and order.index("per") != i + 2:
            return []
    return clauses


def _match(patterns, text):
    return next((m for p in patterns if (m := p.fullmatch(text))), None)


def _parts(text, sentences, core, options, label, comma):
    # Some compound requests contain punctuation inside the scope.
    if match := _match(core, text):
        return [match]
    clauses = []
    for sentence in sentences:
        if match := _match(core, sentence):
            clauses.append(match)
            continue
        rest = re.sub(label, "", sentence)
        if match := _match(options, rest):
            clauses.append(match)
            continue
        for part in rest.split(comma):
            match = _match(options, part)
            if not match or match.groupdict().get("count"):
                return []
            clauses.append(match)
    return clauses


def _clauses(text):
    text = re.sub(r"[。.?？]$", "", text)
    if re.search("[一-鿿]", text):
        text = re.sub(
            r"(?<=[一-鿿，。：]) | (?=[一-鿿，。：])| (?=ps)",
            "",
            text.replace(",", "，").replace(":", "："),
        )
        sentences = text.split("。")
        core, options, label, comma = _CN, _CN_CLAUSES, r"^约束(?:条件)?：", "，"
    else:
        sentences = text.split(". ")
        core, options, label, comma = _EN, _EN_CLAUSES, r"^constraint: ", ", "
    fields = {}
    parts = _parts(text, sentences, core, options, label, comma)
    for clause in parts or _handoff(text, core is _CN):
        values = {k: v for k, v in clause.groupdict().items() if v is not None}
        if "second" in values and "each" not in clause.groupdict():
            values["each"] = "named"
        for k, v in values.items():
            key = {"restricted": "kind", "only": "kind", "effect": "minimum"}.get(k, k)
            if key in fields:
                return None
            fields[key] = v
    return fields


def cover_phrases(text):
    fields = _clauses(text)
    if not fields or not {"check", "count", "group"} <= fields.keys():
        return None
    check = fields["check"].removesuffix("时间")
    each = fields.get("each", "").strip()
    second = fields.get("second")
    if each == "hold":
        checks = ("setup", "hold")
    elif check in ("setup", "建立"):
        checks = ("setup",)
    elif check in ("hold", "保持"):
        checks = ("hold",)
    else:
        checks = ("setup", "hold")
    if len(checks) == 2 and not each:
        return None
    if (
        len(checks) == 1
        and each
        and each
        not in (
            "每次检查",
            "每个检查",
            "每项检查",
            "per check",
            "for each check",
            "in each check",
        )
    ):
        return None
    if second and (len(checks) != 2 or each not in ("分别", "hold", "named")):
        return None
    first = fields["count"]
    group = _GROUPS[fields["group"]]
    kind = fields.get("kind")
    metric = "cover-" + _KINDS.get(kind, kind) if kind else "cover"
    minimum = fields.get("minimum")
    limits = (first, second or first)
    tail = f" {minimum}" if minimum else ""
    return [
        f"{kind} {group} {metric} {_NUMBERS.get(n, n)}{tail}"
        for kind, n in zip(checks, limits)
    ]
