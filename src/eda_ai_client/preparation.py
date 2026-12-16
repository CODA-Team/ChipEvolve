"""Suggest one initial evidence read. Never interpret it as a complete answer."""

from __future__ import annotations

import re
from collections.abc import Mapping

from . import grid
from .facts import selectors

# Preserve bus indices, local punctuation and hierarchy. Ambiguous names,
# multiple paths, fresh executions and cross-stage comparisons require planning.
_IDENT = r"[A-Za-z0-9_$][A-Za-z0-9_.$/\[\]:-]*"
# Inside quotes, permit native ODB escapes without normalizing the lookup key.
_QUOTED_IDENT = r"[A-Za-z0-9_$](?:[A-Za-z0-9_.$/\[\]:-]|\\[\[\]$])*"
_FLAGS = re.I | re.ASCII
_EXCLUDED = re.compile(
    r"\b(?:fresh|rerun|recompute|submit|execute|run|compare|versus|instead|except|ignore|without|exclude these|do not|not)\b"
    r"|重跑|重新|不要|排除|对比|比较|提交|执行",
    _FLAGS,
)
_STAGES = re.compile(
    r"\b(?:input|placeopt|floorplan|place|global_route|detailed_route|finish)\b",
    re.ASCII,
)


def prepare_evidence(
    question: str, scopes: Mapping[str, str], *, stage: str
) -> dict[str, str] | None:
    """Pure suggestion for a single scoped run, including exact quoted names.

    Only a host with an independently resolved stage may bind these selectors.
    No answer, causal interpretation or authorization follows from this match.
    """
    if (
        not isinstance(question, str)
        or not stage
        or not question
        or len(question) > 4096
    ):
        return None
    if _EXCLUDED.search(question):
        return None
    stages = set(_STAGES.findall(question.lower()))
    if re.search(r"\b(?:at|stage)\s+timing\b", question, _FLAGS):
        stages.add("timing")
    if stages - {stage.lower()}:
        return None
    criteria: list[tuple[str, str, dict[str, str]]] = []

    def add(domain: str, task: str, **options: str) -> None:
        criteria.append((domain, task, options))

    if stage == "global_route" and (proposal := grid.propose(question)):
        add("physical", **proposal)

    regions = re.findall(
        r"(?:\bregion|区域)\s*(\[[^][]+\])\s*(?:[uµμ]m\b|微米)", question, _FLAGS
    )
    if regions:
        if (
            len(regions) != 1
            or not re.search(r"overlap|intersect|重叠|交叠|相交", question, _FLAGS)
            or not re.search(r"macro|standard[- ]cell|宏|标准单元", question, _FLAGS)
        ):
            return None
        add("physical", "region_counts", bbox_um=regions[0])

    paths = re.findall(
        rf'(?:\bfrom\s+|从\s*|\bpath\s+|\()"?({_IDENT})"?\s*(?:to|到|->|→)\s*"?({_IDENT})"?(?=$|[\s,，)])',
        question,
        _FLAGS,
    )
    if paths and re.search(
        r"\b(?:paths?|slack|timing|source_path)\b|路径|裕量", question, _FLAGS
    ):
        hold = bool(re.search(r"\b(?:hold|min)\b|保持", question, _FLAGS))
        setup = bool(re.search(r"\b(?:setup|max)\b|建立", question, _FLAGS))
        if len(paths) != 1 or (hold and setup):
            return None
        start, end = paths[0]
        if "/" not in start and "/" not in end:
            return None
        peaks = bool(re.search(r"slew|capacitance|电容|转换时间", question, _FLAGS))
        footprint = bool(
            re.search(
                r"bbox|bounding.box|macro|distinct instances|物理范围|包围盒|宏单元",
                question,
                _FLAGS,
            )
        )
        if footprint and scopes.get("physical"):
            add(
                "timing",
                "path_review",
                check="hold" if hold else "setup",
                startpoint=start,
                endpoint=end,
                physical=scopes["physical"],
            )
        else:
            add(
                "timing",
                "profile" if peaks else "critical",
                check="hold" if hold else "setup",
                startpoint=start,
                endpoint=end,
            )
    for name in re.findall(
        rf'(?:\bnet\s+|网络\s*)"?({_IDENT})"?(?=[,，]|\s+(?:at|has|with|fanout)\b|的)',
        question,
        _FLAGS,
    ):
        if name.lower() not in {"count", "counts", "names", "type"} and re.search(
            r"load|driver|fanout|receiving|扇出|负载|驱动", question, _FLAGS
        ):
            expanded = bool(
                re.search(
                    r"receiving[ -]instances?|bbox union|接收端|负载范围",
                    question,
                    _FLAGS,
                )
            )
            add("physical", "receivers" if expanded else "net", name=name)
    for name in re.findall(
        rf'(?:\b(?:instance|macro)\s+|实例\s*)"?({_IDENT})"?(?=[,，]|\s+(?:at|has|with|master)\b|的)',
        question,
        _FLAGS,
    ):
        if name.lower() not in {"count", "counts", "names", "type"} and re.search(
            r"bbox|master|orientation|位置|放置", question, _FLAGS
        ):
            add("physical", "instance", name=name)
    if re.search("manhattan|曼哈顿", question, _FLAGS):
        for a, b in re.findall(
            rf'(?:\bfor\s+|\bbetween\s+|实例对\s*)"?({_IDENT})"?\s+(?:and|与)\s+"?({_IDENT})"?(?=[,，\s])',
            question,
            _FLAGS,
        ):
            if a != b:
                add("physical", "pair", name=a, with_instance=b)
    if re.search(r"\binstance\b.*\bnet counts\b", question, _FLAGS):
        add("physical", "inventory")
    if re.search(r"\bworst\b.*\bmax and min\b.*\bpaths\b", question, _FLAGS):
        add("timing", "critical", check="both")
    if len(criteria) != 1:
        return None
    domain, task, options = criteria[0]
    if not scopes.get(domain):
        return None
    try:
        return dict(snapshot=scopes[domain], **selectors(task, options))
    except ValueError:
        return None
