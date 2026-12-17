"""Exact stage sections, canonical report bindings and host-selected fields."""

from __future__ import annotations

import re

from . import grid, report_phrases
from .facts import selectors

_KEYS = {
    "inventory": ("instance_count", "standard_cell_count", "macro_count", "net_count"),
    "core": ("core_bbox_um", "macro_area_um2", "macro_area_percent"),
    "clocks": ("clocks",),
    "max": ("max",),
    "min": ("min",),
}
SECTIONS = tuple(_KEYS)
_FIELDS = {key: part for part, keys in _KEYS.items() for key in keys}
_FLAGS = re.I | re.ASCII
_STAGE = r"[a-zA-Z][a-zA-Z0-9_]*"


def section_schema(sections):
    """Full stored sections use the same typed fields for all wordings."""

    def obj(**props):
        return dict(type="object", properties=props, required=list(props))

    number = dict(type="number")
    name = dict(type="string")
    path = obj(startpoint=name, endpoint=name, slack_ns=number)
    fields = {
        **{k: dict(type="integer") for k in _KEYS["inventory"]},
        "core_bbox_um": dict(type="array", items=number),
        "macro_area_um2": number,
        "macro_area_percent": number,
        "clocks": dict(
            type="array",
            items=obj(name=name, period_ns=number, virtual=dict(type="boolean")),
        ),
        "max": path,
        "min": path,
    }
    return obj(**section_values(fields, sections))


def section_values(answer, sections):
    """Require every field in each requested section of a complete brief."""
    return {k: answer[k] for part in sections.split(",") for k in _KEYS[part]}


def sections_for(fields):
    names = fields.split(",") if isinstance(fields, str) else list(fields)
    if not names or len(set(names)) != len(names) or set(names) - _FIELDS.keys():
        raise ValueError("select distinct stage fields: " + ",".join(_FIELDS))
    return ",".join(
        part for part, keys in _KEYS.items() if set(names).intersection(keys)
    )


def domains(sections: str) -> set[str]:
    selected = set(sections.split(","))
    if selected - _KEYS.keys():
        raise ValueError("unknown stage section")
    result = set()
    if selected & {"inventory", "core"}:
        result.add("physical")
    if selected & {"clocks", "max", "min"}:
        result.add("timing")
    return result


def short(text):
    text = re.sub(
        r"^(?:请|查询|查看|列出|给出|show |list |report |give me )",
        "",
        text.strip(),
        flags=_FLAGS,
    )
    if request := grid.request(text):
        return request
    if re.fullmatch(r"(?:stage|design) brief|阶段概览|设计概览", text, _FLAGS):
        return dict(task="stage_facts", sections=",".join(_KEYS))
    region = re.fullmatch(
        r"(?:区域实例与宏名单|区域统计和宏名单|region (?:counts and )?macro names)\s*(\[[-.0-9, ]+\])\s*(?:um|µm|μm|微米)",
        text,
        _FLAGS,
    )
    if region:
        return dict(task="region_macros", bbox_um=region[1])
    parts = []
    for clause in re.split(r"\s*(?:[,，、]|以及|及)\s*", text):
        match = next(
            (
                k
                for k, v in report_phrases.SHORT.items()
                if re.fullmatch(v, clause, _FLAGS)
            ),
            None,
        )
        if not match:
            return None
        parts.extend(match.split(","))
    if len(parts) == len(set(parts)):
        return dict(task="stage_facts", sections=",".join(parts))
    return None


def scoped(text, stages, current):
    """Read report sections only when scope and all requested quantities parse."""
    from .measurement_questions import _scope

    def match(pattern, value):
        return re.fullmatch(pattern, value, _FLAGS)

    text = text.strip().rstrip("?？。.")
    text = re.sub(
        r"^(?:请|麻烦)?(?:列出|统计|查询|给出|看看|帮我查)|^(?:please )?(?:show (?:me )?|list |give me |report |i need )",
        "",
        text,
        flags=_FLAGS,
    ).strip()
    # Explicit stage pair, unambiguous order of the subtraction.
    pair = match(
        rf"({_STAGE}) *[和与] *({_STAGE}) *的?(.+?)(?:数量|数)[，,]?(?:以及|及|并给出|和)后者减前者的(.+?)(?:数量|数)?变化",
        text,
    )
    if pair:
        a, b = pair[1], pair[2]
        if a not in stages or b not in stages or stages[a] == stages[b]:
            return None

        def names(body):
            items = re.split("[和与、]", body.replace("网络", "网"))
            return set(items) if len(set(items)) == len(items) else set()

        if names(pair[3]) == {"宏", "网", "实例"} and names(pair[4]) == {"网", "实例"}:
            return dict(snapshot=stages[a], task="inventory_history", to=stages[b])
        return None
    if len(text) > 1024:
        return None
    text = report_phrases.framing(text)
    text = re.sub(r"^(?:from |the )(?=stage )", "", text, flags=_FLAGS)
    text = re.sub(r"^设计在", "在", text)
    text = re.sub(r"^阶段 *(?=[a-zA-Z])", "", text)
    # The two names of a bilingual stage must agree. Preserve any
    # additional stage for the regular ambiguity checks.
    if "global_route" in stages:
        text = re.sub(
            r"(?i:after global routing)(?: *\(global_route\))?(?=[ ,.]|$)",
            "at global_route",
            text,
        )
        text = re.sub(
            r"(?i:for the routed stage) global_route(?=[ ,.]|$)",
            "at global_route",
            text,
        )
    # An explicit stage in an earlier sentence can carry over. Keep the
    # original stage in the request so the normal ambiguity check still runs.
    for fragment in re.finditer(r" at the same stage(?=,|[?.;]|$)", text, _FLAGS):
        prefix = text[: fragment.start()]
        boundary = max(prefix.rfind(mark) for mark in "?.;")
        if boundary < 0:
            return None
        try:
            _, other, _ = _scope(prefix[:boundary], stages, None)
        except ValueError:
            return None
        if other:
            return None
    text = re.sub(r" at the same stage(?=,|[?.;]|$)", "", text, flags=_FLAGS)
    try:
        name, end, rest = _scope(text, stages, current)
    except ValueError:
        return None
    if end or name not in stages:
        return None
    rest = rest.strip(" ,，")
    if rest.startswith(". ") and re.match(
        rf"^(?:stage )?{re.escape(name)}\. ", text, _FLAGS
    ):
        rest = rest[2:].strip()
    if rest.endswith(" step") and text.endswith(" " + name + " step"):
        rest = rest.removesuffix(" step")
    if rest.startswith("里"):
        rest = rest[1:].strip(" ,，")
    rest = re.sub(r"^完成后[，,] *", "", rest)
    rest = re.sub(r"^能把", "", rest)

    def query(parts):
        return dict(snapshot=stages[name], task="stage_facts", sections=parts)

    if match(
        r"(?:总共|一共|共)?有多少(?:个)?(?:实例[和与]网(?:络)?|网(?:络)?[和与]实例)[?？,，。] *(?:请)?(?:实例)?(?:分成|分为|按)(?:宏[和与](?:普通|标准)单元|(?:标准|普通)单元[和与]宏)(?:分别)?(?:统计|列出|报一下|汇总)",
        rest,
    ):
        return query("inventory")
    worst = match(
        r"(?:已?保存的 *)?(max|min) *(?:路径)?报告中(?:找|选出|列出)(?:裕量|slack)最(?:低|小)的(?:一条|路径)[，,] *(?:把|请给出|给出)?(.+?)(?:一起给我|一起列出|列出)?",
        rest,
    )
    if worst:
        tokens = re.split("[、和与]", worst[2].replace("slack", "裕量"))
        if len(tokens) == 3 and set(tokens) == {"起点", "终点", "裕量"}:
            return query(worst[1].lower())
    if opts := grid.request(rest):
        try:
            return dict(snapshot=stages[name], **selectors(opts.pop("task"), opts))
        except ValueError:
            return None
    if parts := report_phrases.sections(rest):
        return query(parts)
    return None


def project(result, fields):
    if not isinstance(fields, str):
        raise ValueError("expected comma-separated stage fields")
    if result["task"] != "stage_facts":
        raise ValueError("expected a stage report")
    if result["status"] != "available":
        return result
    try:
        sections_for(fields)
        return dict(result, answer={k: result["answer"][k] for k in fields.split(",")})
    except (KeyError, ValueError):
        return dict(
            status="needs_investigation",
            receipt=result["receipt"],
            reason="stage field unavailable",
        )


def canonical(text, stages, current, fields):
    """Trusted shape is authoritative. Bind stage/region slots, never a new calculation."""
    if not fields or fields - (
        _FIELDS.keys()
        | {
            "layer",
            "x_index",
            "y_index",
            "capacity",
            "usage",
            "overflow",
            "macro_names",
            "stages",
            "instance_change",
            "net_change",
        }
    ):
        return None

    # Only consume the complete host template. Extra instructions cannot
    # silently become a valid report just because its keys look familiar.
    text = (
        re.sub(
            r' Return \{"answer": \.\.\.\} using the supplied schema\.(?: Names must retain hierarchy and bus indices\.)?$',
            "",
            text,
            flags=_FLAGS,
        )
        .strip()
        .removesuffix(".")
    )

    def match(pattern):
        return re.fullmatch(pattern, text, _FLAGS)

    if "overflow" in fields:
        return grid.report(text, stages, fields)
    if "stages" in fields:
        order = match(
            rf"compare (?:all (?:three|two) )?(?:stages|states) ({_STAGE}(?:/{_STAGE}){{1,2}}): instance/net/macro counts(?:, and final-minus-(initial|input|first) changes in instances and nets)?"
        )
        if not order or fields - {"stages", "instance_change", "net_change"}:
            return None
        names = order[1].split("/")
        if any(n not in stages for n in names) or len(
            {stages[n] for n in names}
        ) != len(names):
            return None
        if (order[2] or "").lower() == "input" and names[0] != "input":
            return None
        if ("three " in text.lower() and len(names) != 3) or (
            "two " in text.lower() and len(names) != 2
        ):
            return None
        keys = ["snapshot", "via", "to"] if len(names) == 3 else ["snapshot", "to"]
        return dict(zip(keys, [stages[n] for n in names]), task="inventory_history")
    bbox = r"region (\[[-.0-9, ]+\]) (?:um|µm|μm)"
    counts = match(
        rf"in {bbox}(?: around [A-Za-z0-9_.$/\[\]\\-]+)?, count overlapping macros and standard cells at ({_STAGE})\. require positive bbox intersection area; include partly overlapping instances"
    )
    names_request = match(
        rf"for (?:routing-grid )?{bbox}, count positive-area overlapping standard cells and macros and list intersecting macro names sorted(?: at ({_STAGE}))?(?:\. geometry alone does not prove congestion causality)?"
    )
    if region := counts or names_request:
        name = region[2] or current
        if (
            name not in stages
            or fields - {"macro_count", "standard_cell_count", "macro_names"}
            or (counts and "macro_names" in fields)
        ):
            return None
        task = "region_macros" if "macro_names" in fields else "region_counts"
        return dict(snapshot=stages[name], **selectors(task, dict(bbox_um=region[1])))
    if fields - _FIELDS.keys():
        return None
    parts = sections_for(fields)
    patterns = {
        "inventory": rf"at ({_STAGE}), report instance, standard-cell, macro and net counts",
        "core": rf"report core bbox \[xmin,ymin,xmax,ymax\], total macro bbox area and its percentage of core area at ({_STAGE})",
        "clocks": rf"(?:list|report) (?:all )?clocks(?: at ({_STAGE}))?(?: sorted by name)?(?:: name, period_ns, virtual)?(?:\. use the original design constraints)?",
        "max,min": rf"report the worst ({_STAGE}) max and min timing-check paths: startpoint, endpoint, slack_ns(?:\. max includes asynchronous checks if reported)?",
    }
    if parts not in patterns or not (binding := match(patterns[parts])):
        return None
    name = binding[1] or current
    if name not in stages:
        return None
    return dict(snapshot=stages[name], task="stage_facts", sections=parts)
