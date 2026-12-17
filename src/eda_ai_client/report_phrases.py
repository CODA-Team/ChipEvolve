"""Compose complete stage report noun phrases, without guessing from keywords."""

from __future__ import annotations

import re

SHORT = {
    "inventory": r"(?:design |cell )?inventory|design counts|设计规模|规模统计|实例和网络统计",
    "core": r"core (?:geometry|bbox and macro area)|核心区(?:和宏面积|几何|面积统计)|核心区与宏面积",
    "clocks": r"(?:all |design )?clocks|clock (?:table|periods)|时钟(?:列表|周期|表)|全部时钟",
    "max,min": r"worst (?:stored )?max and min (?:timing[- ]check )?paths|最差(?:最大和最小|最大最小|双向)延迟路径",
    "max": r"worst (?:stored )?max(?:imum)?[- ](?:delay )?path|最差最大延迟路径",
    "min": r"worst (?:stored )?min(?:imum)?[- ](?:delay )?path|最差最小延迟路径",
}

_FLAGS = re.I | re.ASCII
_VERB = r"(?:get|send(?: me)?|see|show(?: me)?|list|report|include|pull|give(?: me)?|provide|tell me|retrieve|fetch|collect|check)"
_SEP = re.compile(
    r"(?:[，、] *(?:以及|并且) *|,? (?:and|plus|along with|as well as|together with) |[，,]顺便带上|"
    r"[?.;] +(?:also,? |and )?|"
    r"[；。](?:(?:以及|同时|并)?(?:提供|给出|列出)?)|[,，、] *|以及|[和与及])",
    _FLAGS,
)
_REQUEST = re.compile(
    r"^(?:(?:(?:could|can|would) you |please |can i )?(?:please )?"
    rf"{_VERB},? "
    r"|(?:what are|what is|i need|need|i want|i'd like(?: to see)?) "
    r"|请求(?:提供)? *|(?:请问|请|帮我|能否|能不能|可以|麻烦|我想|想)?(?:获取|给我|看一下|列一下|帮忙|提供|查看|查询|列出|统计|把|给出|整理一下) *)",
    _FLAGS,
)
_END = re.compile(
    r" *(?:(?:能否|能|可以)?(?:一起)?(?:发我|给我|列出来|列出|放在一起|放一起|整理一下|汇总一下)(?:吗)?"
    r"| please|, please)$",
    _FLAGS,
)
_PARTS = {
    "inventory": (
        SHORT["inventory"],
        r"全部(?:单元|实例)(?:及|和|与)网(?:络)?数",
        r"(?:complete |full )(?:design )?inventory|设计规模统计",
    ),
    "clocks": (
        SHORT["clocks"],
        r"which clocks (?:appear|are present),? +how long are their periods,? and which (?:ones )?are virtual",
        r"时钟周期[、，]名称[和及]虚拟属性",
        r"clock list|时钟清单",
        r"(?:all |every |each )?clock(?:s|'s)?(?: with (?:its |their )?|[:, ]+)"
        r"(?:name,? )?period(?:s)?(?: in ns)?(?:,? and |, )virtual (?:flags?|status)",
        r"(?:the )?names?, periods?(?: in ns)?(?:,? and |, )virtual flags? (?:of|for) (?:all |each |every )?clocks?",
        r"(?:所有|全部|各个|每个)?时钟(?:的)?(?:名称[、，和及])?周期[、，和及]"
        r"(?:虚拟(?:属性|标志|标记)|是否(?:为|是)?虚拟时钟)",
    ),
    "core": (
        SHORT["core"],
        r"(?:die's )?core (?:box|bbox|bounding box|bounds) (?:and|with) (?:the )?"
        r"(?:total )?macro (?:box |bbox )?area(?: (?:and (?:its )?(?:percentage|share(?: of the core)?)|including its share of the core))?",
        r"core (?:box|bbox|bounding box) with (?:the )?area and core share of (?:the )?macros",
        r"核心区(?:的)?(?:边界|范围|包围盒)[、及和与，]宏(?:单元)?(?:总)?面积"
        r"(?:[和及、]占比|占核心区的比例(?:和宏总面积)?|和它占核心区的百分比)",
    ),
}
_BOTH = r"(?:max *(?:and|和|与|、) *min|min *(?:and|和|与|、) *max)"
_DIRECTION = rf"({_BOTH}|max|min)"
_TARGET = r"(?:checks?|paths?|reports?|samples?|records?)"
_DETAILS = r"(?:,? (?:with|including) (?:both )?(?:endpoints?(?: and slack)?|startpoint, endpoint and slack))?"
_PATH = tuple(
    re.compile(p, _FLAGS)
    for p in (
        rf"worst (?:stored )?{_DIRECTION} (?:timing[- ]check |delay )?{_TARGET}{_DETAILS}",
        rf"{_DIRECTION} path with (?:the )?lowest slack{_DETAILS}",
        rf"lowest slack (?:path|sample) (?:from|in) (?:the |both )?(?:stored )?{_DIRECTION} {_TARGET}{_DETAILS}",
        rf"worst endpoints and slack (?:for|in) (?:each of )?(?:the )?(?:stored )?{_DIRECTION} {_TARGET}",
        rf"(?:最差(?:的)? *{_DIRECTION} *路径)(?:的?(?:起点、终点[和、及] *(?:裕量|slack)|起止点(?:和裕量)?))?",
        rf"{_DIRECTION} *(?:路径)?最差(?:的)?(?:路径|记录)(?:和裕量)?",
        rf"{_DIRECTION} *(?:报告|检查)(?:中|里)(?:的)?(?:裕量最小|最差)的?路径"
        r"(?:(?:的起点、终点[和、及] *(?:裕量|slack))|(?:和起止点))?",
        rf"{_DIRECTION} *(?:分别)?最差的? *(?:slack|裕量) *(?:和|及)(?:对应的)?起止点",
        rf"{_DIRECTION} *检查里 *(?:slack|裕量) *最差的样本是哪一条[？?] *要起点、终点[和及] *(?:slack|裕量) *(?:数值)?",
    )
)
_COMPILED = {
    k: re.compile("|".join(f"(?:{x})" for x in v), _FLAGS) for k, v in _PARTS.items()
}


def framing(text: str) -> str:
    text = _END.sub("", _REQUEST.sub("", text.strip(" ,，:："))).strip()
    return re.sub(r"^以下信息[：:] *", "", text)


# A field accepts its own units. Do not strip units from arbitrary input.
_NS = r"(?: *(?:in |以)?(?:ns|nanoseconds?|纳秒)| *[(（](?:单位(?:为|[：:])?)? *(?:ns|纳秒)[)）])?"
_UM = r"(?: in (?:um|µm|μm|microns?)| *[(（](?:单位(?:为|[：:])?)? *(?:um|µm|μm|微米)[)）])?"
_AREA = r"(?: in (?:[uµμ]m[²2]|square microns?)| *[(（](?:单位(?:为|[：:])?)? *(?:[uµμ]m[²2]|平方微米)[)）])?"
_BOX = r"(?:bounding[- ]box|box|bbox)"
_CLOCK_FIELDS = {
    "name": r"(?:clock )?names?|时钟名|名称|名字",
    "period": rf"(?:clock )?periods?{_NS}|周期{_NS}",
    "virtual": r"virtual (?:flags?|status)|whether (?:each|it) is virtual|(?:每个时钟的)?虚拟(?:属性|标志|标记)|是否(?:为|是)?虚拟时钟",
}
_PATH_FIELDS = {
    "start": r"start[- ]?points?|起点",
    "end": r"end[- ]?points?|终点",
    "slack": rf"(?:slack(?: value)?|(?:松弛|裕量)(?:值|时间)?){_NS}|以 *(?:ns|纳秒) *为单位的 *(?:slack|裕量|松弛) *值?",
}
_CORE_FIELDS = {
    "box": rf"core (?:{_BOX}|rectangle|boundary)(?: coordinates)?{_UM}|(?:核心区(?:域)?|core(?: *区域)?) *(?:的)?(?:矩形|包围盒)?(?:坐标|边界|范围){_UM}",
    "area": rf"(?:(?:total|summed|combined) )?macro (?:{_BOX} )?area{_AREA}|(?:总|综合(?:后的)?|合并(?:后的)?)?宏(?:单元)?的? *(?:边界框|包围盒|{_BOX})? *(?:总)?面积{_AREA}",
    "ratio": r"(?:percentage|share) of (?:the )?core area|(?:其|它|该面积)?占 *(?:核心区(?:域)?|core区域?|core) *(?:面积)?的(?:百分比|比例)|占比",
}
_COUNTS = {
    "instance": r"(?:total )?instances?(?: count)?|总?实例(?:总?数(?:量)?)?",
    "macro": r"(?:total )?macros?(?: count)?|总?宏(?:单元)?(?:总?数(?:量)?)?",
    "standard": r"(?:total )?standard[- ]cells?(?: count)?|总?(?:标准|普通)单元(?:总?数(?:量)?)?",
    "net": r"(?:total )?nets?(?: count)?|总?网(?:络)?(?:总?数(?:量)?)?",
}
_LIST_SEP = re.compile(
    r" *,? +(?:and|as well as) +| *(?:以及|及其|[,，、和与及]) *", _FLAGS
)


def _complete_list(text, fields):
    terms = _LIST_SEP.split(text.strip())
    if len(terms) != len(fields):
        return False
    remaining = dict(fields)
    for term in terms:
        body = re.sub(r"^(?:the|their|its) ", "", term, flags=_FLAGS)
        key = next(
            (
                k
                for k, pattern in remaining.items()
                if re.fullmatch(pattern, body, _FLAGS)
            ),
            None,
        )
        if key is None:
            return False
        del remaining[key]
    return True


def _inventory(text):
    question = re.fullmatch(
        r"how many (.+?)(?: are there| does (?:the )?design have| are present)?(?: in total)?",
        text,
        _FLAGS,
    )
    if question:
        return _complete_list(question[1], _COUNTS)
    if not re.search(
        r"\b(?:counts?|numbers?|inventory broken down by|total)\b|数|多少", text, _FLAGS
    ):
        return False
    body = re.sub(
        r"^(?:(?:(?:full |complete )?inventory broken down by |(?:total )?(?:counts?|numbers?) of ))|(?: counts|各有多少|的?数量)$",
        "",
        text,
        flags=_FLAGS,
    )
    return _complete_list(body, _COUNTS)


# Ranking and path type are separate. "lowest slack from the max report"
# requests a max check, never a min check inferred from 'lowest'.
_RANK = r"(?:worst|(?:min(?:imum)?|lowest|least)[ -]slack)"
_PATH_REQUESTS = tuple(
    re.compile(pattern, _FLAGS)
    for pattern in (
        rf"{_RANK} (?:stored )?{_DIRECTION} (?:timing[- ]check )?(?:paths?|checks?)",
        rf"{_RANK} paths? (?:from|of|in|among) (?:the )?(?:stored )?{_DIRECTION} {_TARGET}",
        rf"(?:已?存储的|保存的)? *{_DIRECTION} *(?:报告|检查)(?:里|中)(?:的)?(?:最差|(?:裕量|slack|松弛值?)最小|最小 *(?:slack|松弛值?|裕量)) *的?路径",
        rf"(?:最差的? *){_DIRECTION} *(?:检查|路径)",
        rf"(?:在)?(?:已?存储的|保存的)? *{_DIRECTION} *(?:时序路径检查|checks?) *(?:中|里)的? *(?:minimum-slack|最小 *(?:slack|松弛值?|裕量)) *的?路径",
        rf"最小 *(?:松弛值?|slack|裕量) *的?路径在(?:已?存储的|保存的)? *{_DIRECTION} *检查(?:中|里)",
    )
)
_DETAILS_START = re.compile(
    r"(?:,? (?:include|including|with|along with) | *[:：] *|, |[，、](?:包括|含)?)",
    _FLAGS,
)


def _enumerated(text: str) -> tuple[str, ...]:
    """Recognize complete field lists independently of requested order."""
    # Convert only explicit check names, not the ranking of a slack value.
    text = re.sub(
        r"(最[大小])(?:延迟)?(?=时序路径检查|检查)",
        lambda m: "max" if m[1] == "最大" else "min",
        text,
    )
    clock = re.sub(
        r"^(?:(?:all |every |each )?clocks?(?:'s)?(?: with |: |, | )|(?:每个|各个|所有|全部)?时钟(?:的|[：:])?)",
        "",
        text,
        flags=_FLAGS,
    )
    clock = re.sub(
        r" (?:of|for) (?:every |each |all )?clocks?$", "", clock, flags=_FLAGS
    )
    if clock != text and _complete_list(clock, _CLOCK_FIELDS):
        return ("clocks",)
    if _complete_list(text, _CORE_FIELDS):
        return ("core",)
    for pattern in _PATH_REQUESTS:
        m = pattern.match(text)
        if not m:
            continue
        rest = text[m.end() :]
        if rest.startswith("的"):
            fields = rest[1:]
        elif prefix := _DETAILS_START.match(rest):
            fields = rest[prefix.end() :].removeprefix("其")
        else:
            continue
        if _complete_list(fields, _PATH_FIELDS):
            kind = m[1].lower()
            return (kind,) if kind in ("min", "max") else ("max", "min")
    return ()


def _atom(raw: str) -> tuple[str, ...]:
    text = re.sub(r"^the ", "", _REQUEST.sub("", raw.strip()), flags=_FLAGS)
    for name, pattern in _COMPILED.items():
        if pattern.fullmatch(text):
            return (name,)
    for key in ("max,min", "max", "min"):
        if re.fullmatch(SHORT[key], text, _FLAGS):
            return tuple(key.split(","))
    if _inventory(text):
        return ("inventory",)
    for pattern in _PATH:
        if m := pattern.fullmatch(text):
            kind = m[1].lower()
            return (kind,) if kind in ("min", "max") else ("max", "min")
    return _enumerated(text)


def sections(text: str) -> str | None:
    """Accept only a complete and unique cover by distinct report sections.

    A separator can belong to a field list inside a report or join two reports.
    Keep all reachable sets at each boundary. Unmatched modifiers, duplicates
    and ambiguous interpretations leave the request with the investigator.
    """
    text = re.sub(r" +([,，、.？?])", r"\1", framing(text))
    if re.fullmatch(
        r"(?:all )?five sections of (?:the )?(?:stage )?report|(?:full )?(?:stage|design) brief|阶段概览|设计概览",
        text,
        _FLAGS,
    ):
        return "inventory,core,clocks,max,min"
    if not text or len(text) > 1024:
        return None
    gaps = list(_SEP.finditer(text))
    if len(gaps) > 32:
        return None
    starts = [0] + [m.end() for m in gaps]
    ends = [m.start() for m in gaps] + [len(text)]
    reachable: dict[int, set[frozenset[str]]] = {0: {frozenset()}}
    for i, start in enumerate(starts):
        if i not in reachable:
            continue
        for j in range(i, len(ends)):
            fields = _atom(text[start : ends[j]])
            if not fields:
                continue
            for previous in reachable[i]:
                if previous.isdisjoint(fields):
                    reachable.setdefault(j + 1, set()).add(previous.union(fields))
    final = reachable.get(len(ends), set())
    if len(final) != 1:
        return None
    selected = next(iter(final))
    return ",".join(
        k for k in ("inventory", "core", "clocks", "max", "min") if k in selected
    )
