"""Compile a small, closed language to verified, read-only fact requests.

The caller supplies roles. No searching other runs, database access, arithmetic
or model inference. A sentence with leftover text must go to investigation.
"""

from __future__ import annotations

import re
from typing import Mapping

from .facts import METRIC_NAMES, selectors

DOMAINS = {"orfs": "metrics", "opensta": "timing", "opendb": "physical"}
_PPA = "WS,WNS,TNS,HOLD_WS,AREA,POWER_TOTAL"
_NAMES = {
    **{k.lower(): k for k in METRIC_NAMES},
    "面积": "AREA",
    "设计面积": "AREA",
    "总功耗": "POWER_TOTAL",
    "功耗": "POWER_TOTAL",
    "power": "POWER_TOTAL",
    "total power": "POWER_TOTAL",
    "signed ws": "WS",
    "建立裕量": "WS",
    "保持裕量": "HOLD_WS",
    "hold的裕量": "HOLD_WS",
    "setup的裕量": "WS",
    "最差裕量": "WS",
    "worst slack": "WS",
    "setup slack": "WS",
    "hold slack": "HOLD_WS",
    **{f"setup {k}": k.upper() for k in ("ws", "wns", "tns")},
    **{f"hold {k}": "HOLD_" + k.upper() for k in ("ws", "wns", "tns")},
}
_COUNTS = r"(?:instances?|nets?|macros?|实例|宏块|宏单元|网络)"
_SEP = r"\s*(?:[,，、/]\s*(?:and\s+)?|\band\b|和|与|及)\s*"
_PREFIX = re.compile(
    r"^(?:先给我|先查|能否|能不能|告诉我|请告诉我|please\s+|请问|请|帮我|给我|查一下|查下|看看|列出|显示|查询|报告|(?:这次|这个)设计的?|"
    r"(?:could you|can you|tell me|show me|show|list|report|give me|give|what is|what's|what are|get|the)\s+)",
    re.I | re.ASCII,
)
_SUFFIX = re.compile(
    r"(?:分别是多少|是多少|各有多少个?|有多少个?|多少个?|是什么|有哪些|是多少个|\s+with units)$",
    re.I | re.ASCII,
)


# These forms must consume the whole remaining request. In particular, never
# treat a leading hold qualifier as applying to an arbitrary list of metrics.
_CHECK = r"(setup|hold)"
_SLACK = r"(ws|wns|tns|(?:worst |signed )?slack|(?:最差)?裕量)"


def _qualified_metric(text: str) -> str | None:
    prefix = re.fullmatch(
        rf"{_CHECK}(?: checks?)?(?:\s*的\s*|\s+|(?=最差|裕量)){_SLACK}", text, re.ASCII
    )
    suffix = re.fullmatch(
        rf"{_SLACK} (?:for|on) (?:the )?{_CHECK}(?: side| checks?)?", text, re.ASCII
    )
    if prefix:
        check, label = prefix.groups()
    elif suffix:
        label, check = suffix.groups()
    else:
        return None
    name = label.upper() if label in ("ws", "wns", "tns") else "WS"
    return ("HOLD_" if check == "hold" else "") + name


def _single_value(body: str) -> str | None:
    # Value requests name exactly one quantity. Preserve units, conditions and
    # remaining text so they cannot silently turn into an unqualified lookup.
    metric = re.sub(
        r"^(?:(?:provide|share|tell|fetch|retrieve) (?:me )?)?"
        r"(?:the )?(?:stored |measured )?(?:value (?:for|of) (?:the )?)?(?:metric (?:id )?)?",
        "",
        body,
        flags=re.ASCII,
    )
    metric = re.sub(r"^(?:提供|汇报|报一下)\s*(?:一下)?\s*(?:指标)?", "", metric)
    metric = re.sub(
        r"(?:有多大|的(?:数|测量|已存|存储)?值| metric| value)$", "", metric
    ).strip()
    qualifier = re.fullmatch(
        r"for (setup|hold)(?: checks?)?,? (?:what is|what's|show me) (?:the |our )?(.+)",
        metric,
        re.ASCII,
    )
    if qualifier:
        metric = qualifier[1] + " " + qualifier[2]
    return _qualified_metric(metric) or _NAMES.get(metric)


def _request_subject(text: str) -> str:
    # Deictic phrases refer to the single supplied result. Do not strip
    # stage names, freshness requirements, negations, unit or corner overrides.
    text = re.sub(
        r"^(?:能(?:不能|否)?|可以)?(?:帮我|给我|麻烦)?(?:看看|报|查|发我|给我|给(?=一下)|告诉我)(?:一下|下)?",
        "",
        text,
    ).strip()
    text = re.sub(
        r"^(?:(?:当前|现在)的?|这次|这(?:个)?(?:版本|版))(?:这版|设计|版图)?(?:里|中|跑下来)?的?",
        "",
        text,
    ).strip()
    text = re.sub(
        r"^(?:i need |i(?:'m| am) looking for |can i (?:get|have) |could i (?:get|have) )(?:the )?",
        "",
        text,
        flags=re.I | re.ASCII,
    ).strip()
    return re.sub(r"(?:呀|吧|吗|呢|啊)$", "", text).strip()


def _metrics(text: str) -> str | None:
    if text in ("ppa", "ppa指标", "ppa metrics"):
        return _PPA
    parts = re.split(_SEP, text, flags=re.ASCII)
    if not parts or any(s not in _NAMES for s in parts):
        return None
    names = [_NAMES[s] for s in parts]
    if len(set(names)) != len(names):
        return None
    # "hold WS and TNS" may apply the qualifier to both metrics.
    hold = False
    for name, part in zip(names, parts):
        if hold and part in ("ws", "wns", "tns"):
            return None
        hold = name.startswith("HOLD_")
    return ",".join(names)


def _path(text: str) -> dict[str, str] | None:
    filters: dict[str, str] = {}
    # Preserve exact case, hierarchy, escapes and bus indices.
    match = re.fullmatch(
        r'(.+?)\s*(?:from|从)\s*"([^"]+)"\s*(?:to|到)\s*"([^"]+)"',
        text,
        re.I | re.ASCII,
    )
    if match:
        text, filters["startpoint"], filters["endpoint"] = match.groups()
    text = text.lower()
    peak = re.fullmatch(r"peak slew and load (?:of|on) (?:the )?(.+)", text)
    if peak:
        text = peak[1] + " profile"
    if text.endswith("paths") and not re.search(
        r"worst|critical|top |setup and hold|setup/hold", text
    ):
        return None
    if text in ("路径", "时序路径", "path"):
        return None
    match = re.fullmatch(
        r"(?:(?:top\s*|前\s*|(?=[0-9]+ (?:worst|critical) ))(10|[1-9])\s*(?:条)?)?"
        r"(?:worst |critical |最差的?|关键)?\s*(?:stored |已存储的?)?"
        r"(setup\s*(?:and|和|/|与)\s*hold|setup|hold|建立|保持)?\s*"
        r"(?:最差的?|关键|worst |critical )?(?:时序)?(?:路径|paths?)"
        r"(?:的?\s*(?:延迟拆分|延时分解|单元和连线延迟|delay split|including cell and wire increments|"
        r"最大转换时间和负载|最大slew和电容|profile|peak slew and load))?",
        text,
    )
    if not match:
        return None
    limit, kind = match.groups()
    check = {
        None: "setup",
        "setup": "setup",
        "建立": "setup",
        "hold": "hold",
        "保持": "hold",
    }.get(kind, "both")
    task = "profile" if re.search(r"最大|peak|profile", text) else "critical"
    return dict(task=task, check=check, limit=limit or "1", **filters)


def _parse(question: str) -> tuple[str, dict[str, str]] | None:
    if len(question) > 1024 or not question.strip():
        return None
    text = question.strip().rstrip("?？。!！.").strip()
    for _ in range(4):
        text = _PREFIX.sub("", text).strip()
    text = _request_subject(text)
    requested_count = bool(
        re.search(
            r"多少|个数|数量|总数|\b(?:counts?|how many)\b", text, re.ASCII | re.I
        )
    )
    text = _SUFFIX.sub("", text).strip()
    lower = text.lower()
    # Handle articles only before named report nouns, never inside identifiers.
    if lower in ("设计概览", "设计摘要") or re.fullmatch(
        r"(?:a )?design (?:summary|overview)", lower
    ):
        return "metrics", dict(task="summary", check="both")
    if lower in (
        "候选评审",
        "对比两个设计的ppa、最差路径和单元变化",
        "candidate review",
        "a candidate review",
        "compare ppa, worst paths and master changes",
    ):
        return "metrics", dict(task="review", check="both")
    if lower in (
        "单元替换统计",
        "实例变化",
        "master变化",
        "master changes",
        "instance changes",
        "compare instance masters",
    ) or re.fullmatch(
        r"(?:(?:how many|count) instances (?:that )?(?:changed|switched) masters?|"
        r"有多少个?实例(?:更换了?|替换了?|改变了?)\s*master)",
        lower,
    ):
        return "physical", dict(task="changes")
    if lower in ("inventory", "实例统计", "物理统计") or (
        requested_count
        and re.fullmatch(
            rf"(?:how many |count (?:all )?|(?:一?共)?有多少个?)?{_COUNTS}(?:{_SEP}{_COUNTS})*(?:\s*(?:counts?|are there|does the design contain|数量|个数|总数|各有多少个?))?",
            lower,
            re.ASCII,
        )
    ):
        return "physical", dict(task="inventory")
    pair = re.fullmatch(
        r'(?:instance pair|实例对)\s*"([^"]+)"\s*(?:and|和|与|,)\s*"([^"]+)"',
        text,
        re.ASCII | re.I,
    )
    if pair and pair[1] != pair[2]:
        return "physical", dict(task="pair", name=pair[1], with_instance=pair[2])
    reverse = re.fullmatch(
        r'(master|fanout) of (?:the )?(instance|net)\s*"([^"]+)"', text, re.ASCII | re.I
    )
    if reverse:
        text = f'{reverse[2]} "{reverse[3]}" {reverse[1]}'
    entity = re.fullmatch(
        r'(实例|instance|网络|net)\s*"([^"]+)"\s*(?:的?\s*(扇出|fanout|master|位置|placement))?',
        text,
        re.ASCII | re.I,
    )
    if entity:
        kind, name, detail = entity.groups()
        task = "instance" if kind.lower() in ("实例", "instance") else "net"
        if detail and (detail.lower() in ("扇出", "fanout")) != (task == "net"):
            return None
        return "physical", dict(task=task, name=name)
    paths = _path(text)
    if paths:
        return "timing", paths
    if re.fullmatch(r"总?功耗是多少瓦", lower):
        return "metrics", dict(task="metrics", names="POWER_TOTAL")
    delta = re.fullmatch(r"候选(?:比|相对)基线的?(.+?)变化(?:了(?:多少)?|量)?", lower)
    if delta:
        lower = "比较" + delta[1]
    compare = re.fullmatch(r"(?:compare |对比|比较)\s*(.+)", lower)
    body = compare[1] if compare else lower
    corner = re.fullmatch(
        r'(.+?)\s*(?:at corner|corner|工艺角)\s*"([^"]+)"', text, re.ASCII | re.I
    )
    if corner:
        body = re.sub(r"^(?:compare |对比|比较)\s*", "", corner[1].lower())
    names = _metrics(body) or _single_value(body)
    if names:
        options = dict(task="compare" if compare else "metrics", names=names)
        if corner:
            options["corner"] = corner[2]
        return "metrics", options
    return None


def compile_question(
    question: str,
    baseline: Mapping[str, str],
    candidate: Mapping[str, str] | None = None,
) -> dict[str, str] | None:
    """Return normalized call arguments or None. Bind by domain, never by order.

    A pair accepts comparison requests only. Single-run reads on two possible
    subjects need disambiguation. Values may be aliases or exact snapshot IDs.
    """
    if (
        not isinstance(question, str)
        or len(question) > 4096
        or any(ord(c) < 32 for c in question)
    ):
        return None
    planned = _parse(question)
    if planned is None:
        if candidate is not None:
            return None
        from .inspections import _short

        text = _PREFIX.sub("", question.strip().rstrip("?？。"), count=1)
        try:
            report = _short(text)
            if not report or report["task"] == "directed":
                return None
            task = report.pop("task")
            physical = baseline["physical"]
            snapshot = physical
            if task in ("path_map", "peak_load", "path_review"):
                snapshot = baseline["timing"]
                report["physical"] = physical
            if not isinstance(snapshot, str) or not snapshot.strip():
                return None
            return dict(snapshot=snapshot, **selectors(task, report))
        except (KeyError, ValueError):
            return None
    domain, options = planned
    task = options.pop("task")
    paired = task in ("compare", "changes", "review")
    if paired != (candidate is not None):
        return None
    try:
        snapshot = baseline[domain]
        if task in ("summary", "review"):
            options.update(timing=baseline["timing"], physical=baseline["physical"])
        if candidate is not None:
            options["to"] = candidate[domain]
            if task == "review":
                options.update(
                    to_timing=candidate["timing"], to_physical=candidate["physical"]
                )
            if set(baseline.values()) & set(candidate.values()):
                return None
    except KeyError:
        return None
    if any(
        not isinstance(s, str) or not s.strip() for s in [snapshot, *options.values()]
    ):
        return None
    return dict(snapshot=snapshot, **selectors(task, options))
