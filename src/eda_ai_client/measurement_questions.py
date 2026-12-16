"""Compile a whole numeric question or decline it.

Resolve an explicit scope, split conjuncts, then bind a named quantity and
(optional) comparator in each. No search for isolated matching substrings.
"""

from __future__ import annotations

import re
from typing import Mapping

from .measurements import CHANGES, TIMING, measure_fields

_LABELS = {
    "布局": "place",
    "全局布线": "global_route",
    "全局路由": "global_route",
    "详细布线": "detailed_route",
    "详细路由": "detailed_route",
    "布图规划": "floorplan",
}


def _scope(
    text: str, stages: Mapping[str, str], current: str | None
) -> tuple[str, str | None, str]:
    aliases = {s: s for s in stages}
    aliases.update({k: v for k, v in _LABELS.items() if v in stages})
    keys = "|".join(re.escape(k) for k in sorted(aliases, key=len, reverse=True))
    if not keys:
        raise ValueError
    name = rf"(?<![a-zA-Z0-9_])({keys})(?![a-zA-Z0-9_])"

    # Reject conflicting selections before stripping a current-stage modifier.
    if re.search(r"当前|\b(?:active|current)\b", text, re.I | re.ASCII):
        if not current or any(
            aliases[m[1]] != current for m in re.finditer(name, text)
        ):
            raise ValueError

    # Treat a deictic label as a scope only when the host selected one.
    if current:
        text = re.sub(
            r"(?i:\b(?:in|for|at|of) (?:the )?(?:active|current) (?:snapshot|stage))(?=$|[ ,])",
            lambda m: "at " + current if not text[m.end() :].strip() else m[0],
            text,
        )
        text = re.sub(
            rf"(?i:(?:active|current) (?:snapshot |stage )?)(?={re.escape(current)}\b)",
            "",
            text,
        )
        text = re.sub(
            rf"(?<=\b{re.escape(current)}) (?i:active|current) (?=snapshot|stage)",
            " ",
            text,
        )
        text = re.sub(rf"当前(?={name})", "", text)
        text = re.sub(
            r"^(?:请提供|请问|请)?当前(?:设计|快照|阶段|设置|数据)(?:下|中|的)?[，, ]*",
            "",
            text,
        )

    # A bilingual scope label is allowed only when both names resolve identically.
    def bilingual(m: re.Match[str]) -> str:
        if aliases[m[1]] != aliases[m[2]]:
            raise ValueError
        return m[1]

    text = re.sub(
        rf"{name} *[（(] *(?:(?i:single stage) )?{name} *[)）]", bilingual, text
    )
    phase = rf"(?:单阶段 *|(?i:single stage|stage) )?{name}(?: *(?:阶段|快照)| (?i:stage|snapshot))?"
    pair = re.compile(
        rf"(?:(?i:(?:when moving |after transitioning |during the transition |in the transition |for the transition )?from) |在?从 *)?{phase}(?: *(?:→|->|走到|过渡到|变为|到|至) *| (?i:to) ){phase}(?:时|中|下)?"
    )
    simple = re.compile(
        rf"(?:(?<![a-zA-Z])(?i:(?:at|in|after|for|during) (?:the )?)|在 *)?{phase}(?:时|中|下)?"
    )

    def remove(m: re.Match[str], s: str) -> str:
        left, right = s[: m.start()].strip(), s[m.end() :].strip()
        if (
            left
            and right
            and m[0] == m[1]
            and left[-1] not in ",，"
            and right[0] not in ",，"
        ):
            raise ValueError
        if right.startswith(("的", "'s ")):
            right = right.removeprefix("的").removeprefix("'s ").strip()
        return (left + " " + right).strip(" ,，:：")

    if m := pair.search(text):
        a, b = aliases[m[1]], aliases[m[2]]
        if stages[a] == stages[b]:
            raise ValueError
        rest = remove(m, text)
        extra = list(simple.finditer(rest))
        if extra:
            if (
                len(extra) != 1
                or aliases[extra[0][1]] != b
                or extra[0][0] == extra[0][1]
            ):
                raise ValueError
            rest = remove(extra[0], rest)
        return a, b, rest
    matches = list(simple.finditer(text))
    if not matches and current:
        return current, None, text
    (only,) = matches
    return aliases[only[1]], None, remove(only, text)


_ENGLISH = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
_DIGITS = "零一二三四五六七八九"


def _integer(text: str) -> str:
    if text in _ENGLISH:
        return str(_ENGLISH.index(text))
    if text == "零":
        return "0"
    # Parse canonical Chinese hundreds/tens without dropping a missing place.
    m = re.fullmatch(
        r"(?:([一二三四五六七八九])百)?(?:([一二三四五六七八九]?)十)?(零?)([一二三四五六七八九]?)",
        text,
    )
    if not m or not text:
        raise ValueError
    hundreds, tens, gap, last = m.groups()
    if bool(gap) != bool(hundreds and tens is None and last) or (
        hundreds and tens == ""
    ):
        raise ValueError
    return str(
        _DIGITS.index(hundreds or "") * 100
        + (0 if tens is None else _DIGITS.index(tens or "一") * 10)
        + _DIGITS.index(last)
    )


_RELATIONS = {
    "<=": (
        "at most",
        "no more than",
        "not more than",
        "less than or equal to",
        "no greater than",
        "不高于",
        "不大于",
        "小于等于",
        "小于或等于",
        "等于或小于",
        "不超过",
        "至多",
        "≤",
        "<=",
    ),
    ">=": (
        "at least",
        "no less than",
        "not less than",
        "greater than or equal to",
        "no fewer than",
        "不少于",
        "不低于",
        "不小于",
        "大于等于",
        "大于或等于",
        "等于或大于",
        "至少",
        "≥",
        ">=",
    ),
    "<": (
        "fewer than",
        "less than",
        "below",
        "under",
        "低于",
        "少于",
        "小于",
        "不足",
        "<",
    ),
    ">": (
        "more than",
        "greater than",
        "above",
        "over",
        "exceeds",
        "超过",
        "大于",
        "多于",
        "高于",
        ">",
    ),
    "=": ("equal to", "equals", "exactly", "为", "等于", "恰好", "正好", "="),
}
_OPS = {word: op for op, words in _RELATIONS.items() for word in words}
_OP = "|".join(map(re.escape, sorted(_OPS, key=len, reverse=True)))
_NUMBER = (
    r"(?:[0-9]{1,12}(?:\.[0-9]{1,12})?|[零一二三四五六七八九十百]{1,6}|"
    + "|".join(reversed(_ENGLISH))
    + ")"
)
_TEST = re.compile(rf"({_OP}) *(负 *|-)?({_NUMBER})(?: *(ns|纳秒|nanoseconds?))?")
_HIGHEST = r"(?:highest[- ]fanout|maximum[- ]fanout|max[- ]fanout)"
_NET = rf"(?:the )?(?:{_HIGHEST} (?:signal )?net|(?:signal )?net with (?:the )?(?:most loads|(?:highest|maximum) fanout))"
_CN_NET = r"(?:扇出最[高大]的?|最[高大]扇出的?)(?:signal *|信号)?(?:网络|网)"
_FIELDS = {
    "max_fanout": rf"(?:max(?:imum)?|highest) (?:signal (?:net )?)?fan[- ]?out|fanout of {_NET}|(?:信号网(?:络)?的?)?最[高大](?:信号网?)?扇出(?:数值|数|值)?|{_CN_NET}的?(?:扇出|负载)(?:数|值|数量)?",
    "receiving_instance_count": rf"(?:distinct |unique )?receiving (?:instances|instance count) (?:of|on|for|connected to) {_NET}|{_CN_NET}的?(?:不同|独立|去重后)?接收(?:端)?实例",
    "macro_count": r"macros?|macro (?:cells?|instances?)|宏(?:单元|模块|实例)?",
    "standard_cell_count": r"standard[- ]cells?|stdcells?|标准单元",
    "net_count": r"nets?|网(?:络)?",
    "instance_count": r"instances?|实例",
    "added_count": r"(?:newly |new )?added instances|instances (?:were |are |have been )?(?:newly )?added|新增(?:的)?(?:实例)?|添加(?:的)?实例|被?添加了? *实例|实例被?新增",
    "removed_count": r"(?:removed|deleted) instances|instances (?:were |are |have been )?(?:removed|deleted)|(?:被|已)?(?:删除|移除|删掉)(?:的)?实例|实例被?(?:删除|移除)",
    "master_changed_count": r"master changes|(?:matched )?instances (?:have|had) a master change|(?:matched )?instances (?:(?:whose|had their) master changed|(?:that )?(?:have )?(?:change[ds]?|changing) (?:their )?(?:cell )?masters?)|(?:matched )?masters (?:were )?changed|(?:已)?(?:换型|更换 *master|改变 *master)(?:的)?实例|实例(?:的)? *master *(?:发生)?(?:变更|变化)",
    "common_count": r"common instances|共有实例",
}
_PATH = {
    "slack": r"slack|裕量",
    "arrival": r"arrival time|到达时间",
    "required": r"required time|要求时间",
    "cell_increment": r"cell increment|单元延时增量",
    "wire_increment": r"wire increment|连线延时增量",
}
for _check, _cn in (("setup", "建立"), ("hold", "保持")):
    for _key, _metric in _PATH.items():
        _FIELDS[f"{_check}_{_key}_ns"] = (
            rf"(?:(?:worst|stored|sampled|已存|已保存|已存储|样本|中|的|最差|最小) *){{0,6}}(?:{_check}|{_cn}) *(?:(?:path|timing|路径|的|样本|中|最差|最小) *){{0,4}}(?:{_metric})"
        )


def _field(phrase: str, *, read: bool = False) -> str:
    text = phrase.strip()
    text = re.sub(r"^(?:the |a |该)?(?:exact )?(?:values? of (?:the )?)?", "", text)
    text = re.sub(r" values?$", "", text)
    text = re.sub(r"(?:的?(?:具体|精确)(?:数值|值))$", "", text)
    text = (
        re.sub(r" *(?:的)? *master *的", "master的", text) if "实例" in text else text
    )
    text = re.sub(r"的?数值$", "", text).strip()
    if read and text.startswith("how many "):
        text = "number of " + text[9:]

    for key, pattern in _FIELDS.items():
        if key in TIMING:
            if re.fullmatch(pattern, text):
                return key
        elif re.fullmatch(
            rf"(?:(?:total )?(?:number|count) of |total |总共|总)?(?:{pattern})(?: count|数量|总数|的数量|数)?",
            text,
        ):
            if (
                read
                and key != "max_fanout"
                and not re.search(r"\b(?:count|number)\b|数|多少", text)
            ):
                raise ValueError("a population list is not a count")
            return key
    raise ValueError("unknown quantity")


def _term(text: str) -> str:
    text = text.strip()
    text = re.sub(
        r" *(?:是否(?:都|均|完全)?(?:为真|成立|正确)|成立吗|对吗|吗|么)$", "", text
    ).strip()
    text = re.sub(
        r"(?<![=<>!])==(?!=)", "=", text.replace("exactly equal to", "equal to")
    )
    text = re.sub(r"^(?:当前|请提供)", "", text).strip()
    text = re.sub(
        r"^((?:总共)?(?:新增|删除|移除))了?多少个?实例$", r"\1实例数", text.strip()
    )
    text = re.sub(r"(?:分别|各)?(?:是多少|为多少|是什么)$", "", text.strip())
    if m := re.fullmatch(
        rf"how many ((?:distinct |unique )?receiving instances) (?:does|did) ({_NET}) have",
        text,
    ):
        text = f"how many {m[1]} of {m[2]}"
    if text.startswith(("有多少", "多少个")):
        text = re.sub(r"^(?:有多少个?|多少个)(.+)", r"\1数", text)
    else:
        text = re.sub("有多少$", "数", text)
    text = re.sub(r"^(?:what (?:is|are|was|were) |what's )", "", text)
    text = re.sub(
        r" *(?:strictly |严格)(?=less than (?!or)|greater than (?!or)|[大小]于(?!等于|或等于)|[<>](?!=))",
        " ",
        text,
    )
    text = re.sub(r"(?<=至少)是|(?<=至多)是|(?<=严格)地", "", text).replace(
        "严格等于", "等于"
    )
    text = re.sub(
        r"^(?:(?:is|are|did|does|do|was|were|has|have) (?:there )?|是否|有没有|有无)",
        "",
        text,
    )
    if re.fullmatch(
        r"(?:(?:一个)?实例(?:也|都)?没(?:有)?(?:删除|删|移除)|no instances (?:were )?(?:removed|deleted))",
        text,
    ):
        return "removed_count=0"
    if m := re.fullmatch(
        r"(.+?) *(?:有无|是否|有没有|为|是|is |was )? *(严格为正|严格为负|非负|非正|positive|negative|nonnegative|non-negative)",
        text,
    ):
        field = _field(m[1])
        if field not in ("setup_slack_ns", "hold_slack_ns"):
            raise ValueError
        return (
            field
            + {
                "非负": ">=",
                "非正": "<=",
                "nonnegative": ">=",
                "non-negative": ">=",
                "严格为正": ">",
                "严格为负": "<",
                "positive": ">",
                "negative": "<",
            }[m[2]]
            + "0"
        )
    if m := re.fullmatch(
        r"(.*?(?:setup|hold|建立|保持).*?)(?:有没有|有无|是否存在|存在)?负裕量", text
    ):
        return _field(m[1] + "裕量") + "<0"
    matches = list(_TEST.finditer(text))
    if not matches:
        return _field(text, read=True)
    (test,) = matches
    left = text[: test.start()].strip()
    right = text[test.end() :].strip()
    left = re.sub(
        r"(?:\b(?:is|was|are|were|be|reaching|of|has|have|had)|是否确实|是否|有无|有没有|是不是|是否为|为|是|达到|有)$",
        "",
        left,
    ).strip()
    if left and right:
        if re.fullmatch(r"新增|删除|移除|添加", left) and right in ("个实例", "实例"):
            field = _field(left + "实例")
        elif right in ("个", "个实例", "条", "个标准单元", "个宏单元"):
            field = _field(left)
            if right == "条" and field != "net_count":
                raise ValueError
            if right == "个实例" and field not in CHANGES | {
                "instance_count",
                "receiving_instance_count",
            }:
                raise ValueError
            if right in ("个标准单元", "个宏单元") and _field(right[1:]) != field:
                raise ValueError
        elif re.fullmatch(_NET, left) and right in ("loads", "load pins"):
            field = "max_fanout"
        else:
            raise ValueError
    elif left:
        field = _field(left)
    else:
        field = _field(re.sub("^个", "", right))
    op, sign, n, unit = test.groups()
    if bool(unit) != (field in TIMING) or (sign and not unit) or (unit and right):
        raise ValueError
    if not n[0].isdigit():
        n = _integer(n)
    return field + _OPS[op] + ("-" if sign else "") + n


def _movement_predicate(text):
    """All stated counts move in the same direction or one ranked slack changes."""
    text = re.sub(r"未(?=增加|减少)", "没有", text)
    counts = {
        "实例数": "instance",
        "网数": "net",
        "网络数": "net",
        "宏数": "macro",
        "标准单元数": "standard_cell",
    }
    count = r"(?:instance|net|macro|standard cell)"
    if m := re.fullmatch(
        r"((?:实例数|网数|网络数|宏数|标准单元数)(?:[和与、](?:实例数|网数|网络数|宏数|标准单元数))*)(?:是否)?(?:都|均)?(没有增加|没有减少|增加了?|减少了?|不变)",
        text,
    ):
        keys = [counts[k] for k in re.split("[和与、]", m[1])]
        op = {
            "没有增加": "<=",
            "没有减少": ">=",
            "增加": ">",
            "减少": "<",
            "不变": "=",
        }[m[2].removesuffix("了")]
    elif m := re.fullmatch(
        rf"(?:did )?neither (?:the )?({count})(?: count)? nor (?:the )?({count}) count (increase|decrease)d?",
        text,
    ):
        keys = [m[1], m[2]]
        op = "<=" if m[3] == "increase" else ">="
    elif m := re.fullmatch(
        rf"(?:did )?both (?:the )?({count}) and ({count}) (?:totals|counts) (stay flat or fall|stay flat or rise|increase|decrease|stay constant)",
        text,
    ):
        keys = [m[1], m[2]]
        op = {
            "stay flat or fall": "<=",
            "stay flat or rise": ">=",
            "increase": ">",
            "decrease": "<",
            "stay constant": "=",
        }[m[3]]
    else:
        m = re.fullmatch(
            r"(?:最差 *(min|max) *|(?:最差的 *)?(min|max) *(?:的最差|报告中最小) *)(?:slack|裕量) *(?:是否|有没有)?(严格改善|严格变大|严格变小|严格恶化|没有恶化|没有改善)",
            text,
        )
        if not m:
            return None
        op = {
            "严格改善": ">",
            "严格变大": ">",
            "严格变小": "<",
            "严格恶化": "<",
            "没有恶化": ">=",
            "没有改善": "<=",
        }[m[3]]
        return f"delta_{m[1] or m[2]}_slack_ns{op}0"
    return ",".join(f"delta_{key.replace(' ', '_')}_count{op}0" for key in keys)


def _both_checks(text):
    """Compare each stored path type's worst slack independently."""
    kinds = r"(?:min *(?:and|与|和|、) *max|max *(?:and|与|和|、) *min)"
    m = re.fullmatch(
        r"(?:(?:后的?|的)?最差 *(?:松弛时间|裕量|slack) *[，,]?在(?:最大检查和最小检查|最小检查和最大检查)中|"
        r"(?:存储的|保存的)?(?:最大检查和最小检查|最小检查和最大检查)的?最差 *(?:松弛时间|裕量|slack) *|"
        r"(?:for )?worst slack in (?:stored )?(?:max checks and worst slack in (?:stored )?min|min checks and worst slack in (?:stored )?max) checks,? both |"
        rf"(?:both )?worst {kinds} slacks? (?:are )?|(?:最差的? *)?{kinds} *(?:的)?(?:最坏|最差)?(?:裕量|slack) *|"
        rf"(?:保存的 *)?{kinds} *(?:两类)?(?:报告|检查)(?:中)?(?:最坏|最差)(?:裕量|slack) *)(?:是不是|是否)?(?:都|均)? *(.+)",
        text,
    )
    if not m:
        return None
    if re.fullmatch(r"non[- ]?negative|不小于零|非负|至少为零|大于等于零", m[1]):
        suffix = ">=0"
    else:
        limit = _TEST.fullmatch(m[1])
        if not limit or not limit[4] or not limit[3][0].isdigit():
            return None
        suffix = _OPS[limit[1]] + ("-" if limit[2] else "") + limit[3]
    return ",".join(check + "_slack_ns" + suffix for check in ("max", "min"))


def _stage_test(text, stages, current):
    """Bind explicit all-clock, path_type and change predicates as measure terms."""
    limits = r"([0-9]{1,12}(?:\.[0-9]{1,12})?)"
    flags = re.I | re.ASCII
    text = re.sub(
        r"^(?:(?:can|could|would) you (?:please )?(?:confirm|check) (?:if|whether) |(?:please )?(?:confirm|check) (?:if|whether) |check |请?(?:确认|检查|提供关于) *)",
        "",
        text,
        flags=flags,
    )
    # A yes/no label is meaningful only for a complete predicate. Never
    # strip it on the general read path, which could return just a number.
    binary = r"(?:yes *(?:/|or) *no|是 *(?:/|或) *否)"
    text = re.sub(rf"^{binary} *[:：] *|[?？,，] *{binary}\.?$", "", text, flags=flags)
    op_words = {
        "strictly better": ">",
        "strictly higher": ">",
        "strictly worse": "<",
        "strictly lower": "<",
        "no worse": ">=",
        "no better": "<=",
    }
    relation = "(" + "|".join(op_words) + ")"
    m = re.fullmatch(
        rf"(?:is|was) (?:the )?(\w+)(?:'s)? worst (max|min) slack {relation} than (?:at )?(\w+)\.?",
        text,
        flags,
    )
    if m:
        end, kind, direction, start = m.groups()
    elif m := re.fullmatch(
        rf"(?:(?:is|was) )?(?:the )?worst (max|min) slack (?:(?:is|was) )?{relation} at (\w+) than (?:at )?(\w+)\.?",
        text,
        flags,
    ):
        kind, direction, end, start = m.groups()
    if m:
        return (
            start,
            end,
            f"delta_{kind.lower()}_slack_ns{op_words[direction.lower()]}0",
        )

    # The start and end of a comparison must rank the same check.
    stage = r"(?:\w+|" + "|".join(map(re.escape, _LABELS)) + ")"
    slack = r"(?:裕量|slack|松弛度|松弛时间)"
    if m := re.fullmatch(
        rf"(?:是否)?在? *({stage}) *(?:阶段)?的最差 *(最大|最小|max|min) *{slack} *"
        rf"(?:是否)?严格(高|低)于 *({stage}) *(?:阶段)?的最差 *\2 *{slack} *吗?",
        text,
        flags,
    ):
        kind = "max" if m[2].lower() in ("最大", "max") else "min"
        op = ">" if m[3] == "高" else "<"
        return (
            _LABELS.get(m[4], m[4]),
            _LABELS.get(m[1], m[1]),
            f"delta_{kind}_slack_ns{op}0",
        )

    # Keep a repeated bilingual label only if both spellings bind the same scope.
    for label, key in _LABELS.items():
        if key in stages:
            text = re.sub(rf"^{label} +{key}(?= |时|是否)", key, text)
    text = re.sub(r"^(?i:(?:does|is|are) (?:the )?|the )", "", text)
    text = re.sub(
        r"^([a-zA-Z][a-zA-Z0-9_]*|布局|全局布线|全局路由|详细布线|详细路由|布图规划) +时",
        r"\1时",
        text,
    )
    # In directed change predicates a comparison with an explicit reference
    # means the named subject is the destination. Do not interpret bare lists.
    if m := re.fullmatch(
        r"(?:和|与) *([a-zA-Z][a-zA-Z0-9_]*) *相比[，,] *([a-zA-Z][a-zA-Z0-9_]*) *的?(.+)",
        text,
    ):
        text = f"从 {m[1]} 到 {m[2]}，{m[3]}"
    start, end, tail = _scope(text, stages, current)
    tail = re.sub(r"(?:[，,] *对吗|吗)$", "", tail.lower().strip(" ,，.")).strip()
    if end:
        terms = _movement_predicate(tail.replace("数量", "数"))
        return (start, end, terms) if terms else None

    tail = re.sub(r"^(?:are|is|does) ", "", tail)
    tail = tail.removeprefix("the ").strip()
    if terms := _both_checks(tail):
        return start, end, terms

    def quantifier(field, op, value):
        if op == "=":
            return ",".join(k + "_" + field + op + value for k in ("min", "max"))
        return ("max_" if op.startswith("<") else "min_") + field + op + value

    m = re.fullmatch(
        rf"(?:所有时钟(?:的)?周期(?:是否)?(?:都|均)?|(?:all clock periods|every clock period) ) *({_OP}) *{limits} *(?:ns|纳秒|nanoseconds?)",
        tail,
    )
    if m:
        return start, end, quantifier("period_ns", _OPS[m[1]], m[2])
    m = re.fullmatch(
        rf"(?:(?:the )?(?:sum of (?:placed )?macro (?:bounding box|box|bbox) areas|total macro (?:bounding box|box|bbox) area) |宏(?:框|包围盒)总面积(?:是否)?) *({_OP}) *(?:核心区面积的 *)?{limits} *(?:percent|%)(?: of (?:the )?core area)?",
        tail,
    )
    if m and ("核心区面积" in tail or "core area" in tail):
        return start, end, "macro_area_percent" + _OPS[m[1]] + m[2]
    m = re.fullmatch(
        r"(?:have )?non[- ]?negative slack in (?:both )?(?:the )?(?:stored )?(max and min|min and max|min|max) (?:checks|paths|reports)",
        tail,
    )
    if m:
        return start, end, ",".join(k + "_slack_ns>=0" for k in m[1].split(" and "))
    m = re.fullmatch(
        rf"(?:the )?(?:worst (max|min) slack|最差 *(max|min) *裕量(?:是否)?) *({_OP}) *(-?){limits} *(?:ns|纳秒|nanoseconds?)",
        tail,
    )
    if m:
        return start, end, (m[1] or m[2]) + "_slack_ns" + _OPS[m[3]] + m[4] + m[5]
    if re.fullmatch(
        r"(?:是否)?(?:同时)?(?:存在|有|包含)(?:非虚拟和虚拟时钟|虚拟和非虚拟时钟|非虚拟时钟(?:且(?:同时)?有|和)虚拟时钟|虚拟时钟(?:且(?:同时)?有|和)非虚拟时钟)(?:的信息)?|(?:have|has|there) both (?:virtual and non[- ]virtual|non[- ]virtual and virtual) clocks",
        tail,
    ):
        return start, end, "physical_clock_count>0,virtual_clock_count>0"
    return None


def compile_measurement(
    text: str,
    stages: Mapping[str, str],
    *,
    current: str | None = None,
    baseline: str | None = None,
) -> dict[str, str] | None:
    """A stage-qualified collection or conjunction. Fail closed on extra meaning."""
    if not text or len(text) > 1024 or any(ord(c) < 32 for c in text):
        return None
    try:
        text = re.sub(r" +", " ", text.strip().rstrip("?？。"))
        text = re.sub(r"^(?i:hey|hi)[, ]+", "", text)
        text = re.sub(
            r"\x60([a-zA-Z][a-zA-Z0-9_]*)\x60",
            lambda m: m[1] if m[1] in stages else m[0],
            text,
        )
        if stage_test := _stage_test(text, stages, current):
            start, end, measures = stage_test
            measure_fields(measures)
            if start not in stages or (
                end and (end not in stages or stages[start] == stages[end])
            ):
                return None
            result = dict(snapshot=stages[start], task="measure", measures=measures)
            if end:
                result["to"] = stages[end]
            return result
        start, end, tail = _scope(text, stages, current)
        tail = re.sub(" +", " ", tail.lower().strip("。?.？ ,，"))
        tail = re.sub(r"^(?:the |当前(?:已保存的样本中[，,]|的)?)", "", tail)
        tail = re.sub(
            r"^(?:请|请问|请帮我|麻烦|帮我)?(?:确认一下|确认|看一下|查一下|检查|查询|列出|给出|统计|看看) *[，,] *",
            "",
            tail,
        )
        tail = re.sub(
            r"^(?:are (?:all )?(?:the )?(?:following )?(?:conditions|comparisons) (?:true|satisfied)|(?:请确认)?(?:所有|以下|下列)?(?:条件|比较)是否(?:都|均)?(?:为真|正确|满足|成立)|是否满足(?:以下|下列)条件) *[:：] *",
            "",
            tail,
        )
        tail = re.sub(r"^is (?:the )?meeting the criteria (?:where|that) ", "", tail)
        tail = re.sub(
            r"^(?:is|are) (?:each|every|all) comparisons? true, (?:including equality, )?(?:including that|where|with) ",
            "",
            tail,
        )
        tail = re.sub(r"(?<=and )that ", "", tail)
        tail = re.sub(
            r"^(?:(?:please|can you|could you) (?:please )?|请问|请|帮我)?(?:提供|tell me (?:if |whether )?|give (?:me )?|list |report |show (?:me )?|check (?:if |whether )?|confirm (?:if |whether )?|确认一下|确认|查一下|列出|给出|检查|统计)?",
            "",
            tail,
        )
        tail = re.sub(
            r"^(?:(?:is|does) (?:the )?(?:meet |satisfy )?(?:all |the )?conditions? (?:satisfied )?(?:that|where|when) |是否(?:以下|下列|所有)?条件(?:都|全部)?(?:满足|成立)[：:] *)",
            "",
            tail,
        )
        tail = re.sub(r"(?:[，,]?(?:对吗|吗|呢|么))$", "", tail)
        tail = re.sub(
            r"(?:的条件下)?[，,] *(?:所有|以上)条件是否都(?:成立|满足)$", "", tail
        )
        tail = re.sub(
            r"\b([0-9]{1,3}(?:,[0-9]{3})+)\b",
            lambda m: m[0].replace(",", ""),
            tail,
            flags=re.ASCII,
        )
        # An ellipsis about the receivers inherits only an explicitly ranked net.
        if m := re.fullmatch(
            rf"(.+?{_NET} (?:have|has) .+? loads?) on (.+?) (receiving instances)", tail
        ):
            tail = (
                m[1] + " and " + m[2] + " " + m[3] + " of the highest fanout signal net"
            )
        clauses = re.split(
            r" *(?:[,;]?\s+and\s+|,?\s+with\s+(?!most loads|(?:the )?(?:highest|maximum) fanout)|[,，]? *(?:并且|而且|同时|以及|且)|[,，、;；?？]|和|与) *",
            tail,
        )
        if len(clauses) > 8 or any(not s for s in clauses):
            return None
        terms = [_term(clause) for clause in clauses]
        measures = ",".join(terms)
        fields = measure_fields(measures)
        if fields & CHANGES and not end and baseline and start == current:
            start, end = baseline, start
        if bool(end) != bool(fields & CHANGES):
            return None
        result = dict(snapshot=stages[start], task="measure", measures=measures)
        if end:
            result["to"] = stages[end]
        return result
    except ValueError:
        return None


# A suggestion is deliberately weaker than a plan. Collect a superset of
# relevant scalars, never a predicate, verdict, command or inferred new scope.
_HINTS = {
    "instance_count": r"\b(?:instance count|number of instances|how many instances)\b|实例(?:总数|数量|数)",
    "standard_cell_count": r"\b(?:standard[- ]cells?|stdcells?)\b|标准单元",
    "macro_count": r"\bmacros?\b|宏(?:单元|模块|实例|数)",
    "net_count": r"\b(?:net count|number of nets|how many nets)\b|网(?:络)?(?:的数量|数量|总数|数)",
    "added_count": r"\b(?:added|additions)\b|新增|添加的",
    "removed_count": r"\b(?:removed|deleted|removals)\b|删除的|移除|删掉的",
    "master_changed_count": r"\bmasters? (?:change\w*|were changed)|\bchang\w* (?:their )?(?:cell )?masters?\b|换型|更换的? *master|master *(?:的 *)?实例数|master *(?:发生)?(?:变更|变化)",
    "common_count": r"\bcommon instances\b|共有实例",
    "max_fanout": r"\b(?:fan[- ]?out|most loads)\b|扇出",
    "receiving_instance_count": r"\breceiving instances?\b|接收端?实例",
}


def prepare_measurements(
    question: str,
    stages: Mapping[str, str],
    *,
    current: str | None,
    baseline: str | None = None,
) -> dict[str, str] | None:
    """Suggest one bounded observation at the designated stage for investigation."""
    if (
        not current
        or current not in stages
        or not isinstance(question, str)
        or len(question) > 4096
        or (
            baseline is not None
            and (baseline not in stages or stages[baseline] == stages[current])
        )
    ):
        return None
    text = " ".join(question.lower().split())
    if re.search(
        r"\b(?:fresh|rerun|recompute|execute|submit|run|apply|ignore|except|without|exclude|instead|versus|vs|not|delete|modify|replace)\b"
        r"|重跑|重新|执行|提交|修改|排除|忽略|不要|对比|改为|替换|补跑|补查|→|->",
        text,
        re.ASCII,
    ):
        return None
    # Global totals are misleading evidence for object and geometry queries.
    if re.search(
        r"\b(?:region|within|inside|bbox|area|overlap\w*|bounding box|pin[s]?|receiving macro|orientation|coordinates?)\b"
        r"|区域|范围内|相交|重叠|包围盒|面积|接收宏|坐标|引脚",
        text,
        re.ASCII,
    ):
        return None
    labels = {
        k: k
        for k in (
            *stages,
            "input",
            "placeopt",
            "floorplan",
            "place",
            "global_route",
            "detailed_route",
            "finish",
        )
    }
    labels.update(_LABELS)
    reference = False
    for name, stage in labels.items():
        if stage == current:
            continue
        for mention in re.finditer(
            rf"(?<![a-z0-9_]){re.escape(name.lower())}(?![a-z0-9_])", text
        ):
            if stage != baseline or not re.search(
                r"(?:\bfrom |从 *)$", text[: mention.start()], re.ASCII
            ):
                return None
            reference = True
    fields = {
        key for key, pattern in _HINTS.items() if re.search(pattern, text, re.ASCII)
    }
    if "max_fanout" not in fields:
        fields.discard("receiving_instance_count")
    for check, cn in (("setup", "建立"), ("hold", "保持")):
        if re.search(rf"\b{check}\b|{cn}", text, re.ASCII):
            for key, pattern in _PATH.items():
                if re.search(pattern, text):
                    fields.add(f"{check}_{key}_ns")
    if not 1 <= len(fields) <= 8 or (reference and not fields & CHANGES):
        return None
    plan = dict(
        task="measure", measures=",".join(sorted(fields)), snapshot=stages[current]
    )
    if fields & CHANGES:
        if not baseline:
            return None
        plan.update(snapshot=stages[baseline], to=stages[current])
    return plan
