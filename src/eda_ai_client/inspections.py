"""Stage-scoped reads and a small typed output projector. Never submit work on read."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import Any

from . import stage_view
from .client import EdaAiClient
from .facts import FactSession, selectors
from .measurement_questions import compile_measurement, prepare_measurements
from .preparation import _IDENT, _QUOTED_IDENT

FLOW_STAGES = (
    "input",
    "floorplan",
    "place",
    "cts",
    "global_route",
    "detailed_route",
    "finish",
)


_COUNT = r"(?:10|[1-9])"
_CHECK = r"(?:setup|hold|建立|保持)"
_STAGE = r"[a-zA-Z][a-zA-Z0-9_]*"
_NAME = rf'(?:"([^"\n]+)"|({_IDENT}))'
_LABELS = {
    "全局布线": "global_route",
    "详细布线": "detailed_route",
    "布局": "place",
    "布图规划": "floorplan",
}
_KINDS = {"实例": "instance", "宏": "macro", "网络": "net"}
_FLAGS = re.I | re.ASCII
_PROMPT = (
    r"(?:please |show (?:me )?|list |give (?:me )?|请|查询|列出|帮我查|查一下|看看)?"
)


def _check(value: str) -> str:
    return {"建立": "setup", "保持": "hold"}.get(value, value.lower())


def _trailing_link_scope(text: str, stages: Mapping[str, str]) -> dict[str, str] | None:
    """Only consume complete two-stage requests. Names may themselves contain stage words."""
    label = rf"(?:{_STAGE}|{'|'.join(_LABELS)})"
    suffix = rf"\s+from ({_STAGE}) to ({_STAGE})\.?"
    kind = r"(instance|macro|net)"
    subject = rf"(?:the )?(?:connections|connectivity) of {kind} {_NAME}"
    opening = (
        r"(?:(?:can you |could you )?(?:review|show|compare|check)|what (?:are|is)) "
    )
    m = re.fullmatch(opening + subject + suffix, text, _FLAGS)
    if not m:
        m = re.fullmatch(
            opening + rf"{kind} {_NAME} (?:connections|connectivity)" + suffix,
            text,
            _FLAGS,
        )
    if not m:
        m = re.fullmatch(
            rf"(实例|宏|网络)\s*{_NAME}\s*从({label})到({label})的?连接(?:情况)?(?:怎么样|如何)?",
            text,
            _FLAGS,
        )
    if m:
        task = _KINDS.get(m[1], m[1].lower()) + "_links"
        args = dict(task=task, name=m[2] or m[3])
        a, b = m[4], m[5]
    else:
        m = re.fullmatch(
            opening
            + rf"(?:the )?shared (?:connections|links) (?:of|between) {_NAME} and {_NAME}"
            + suffix,
            text,
            _FLAGS,
        )
        if not m:
            m = re.fullmatch(
                rf"{_NAME}\s*[和与]\s*{_NAME}\s*从({label})到({label})的?共网(?:情况)?(?:怎么样|如何)?",
                text,
                _FLAGS,
            )
        if not m:
            return None
        args = dict(task="shared_links", name=m[1] or m[2], with_instance=m[3] or m[4])
        a, b = m[5], m[6]
    start, end = (_LABELS.get(s, s) for s in (a, b))
    if start not in stages or end not in stages or stages[start] == stages[end]:
        return None
    try:
        return dict(
            snapshot=stages[start],
            **selectors(args.pop("task"), dict(args, to=stages[end])),
        )
    except ValueError:
        return None


def _link_request(text: str) -> dict[str, str] | None:
    m = re.fullmatch(
        rf"(?:(?:review )?(instance|macro|net) (?:links|connections) (?:of )?|(?:复核|查看)?(实例|宏|网络)连接\s*){_NAME}",
        text,
        _FLAGS,
    )
    if m:
        kind = m[1].lower() if m[1] else _KINDS[m[2]]
        return dict(task=kind + "_links", name=m[3] or m[4])
    m = re.fullmatch(
        rf"(?:(?:review )?shared links (?:between )?|(?:复核|查看)?共网\s*){_NAME}(?: and |\s*[和与]\s*){_NAME}",
        text,
        _FLAGS,
    )
    if m:
        return dict(task="shared_links", name=m[1] or m[2], with_instance=m[3] or m[4])
    return None


def _trace_request(text: str) -> dict[str, str] | None:
    match = re.fullmatch(
        rf"(?:({_CHECK})\s*(?:path trace|trace|路径全量复核)|(?:trace|追踪)\s*({_CHECK})\s*(?:path|路径)?)"
        rf"\s*(?:from |从)?{_NAME}\s*(?: to |->|→|到)\s*{_NAME}",
        text,
        _FLAGS,
    )
    if not match:
        return None
    return dict(
        task="path_trace",
        check=_check(match[1] or match[2]),
        startpoint=match[3] or match[4],
        endpoint=match[5] or match[6],
        sections="pins,peaks,footprint,increments",
    )


def _path_fields(question, stages):
    """Resolve an explicit path and every requested field without a report template."""
    from .path_questions import compile_path_question
    from .path_view import field_schema, sections_for

    if (
        not isinstance(question, str)
        or len(question) > 4096
        or not question.isprintable()
    ):
        return None
    label = rf"(?:{_STAGE}|{'|'.join(_LABELS)})"
    pin = rf'(?:"{_QUOTED_IDENT}"|{_IDENT})'
    match = re.fullmatch(
        rf"{_PROMPT}(?P<scope>(?:at |从)?{label}(?: *(?:->|→|到| to ) *{label}){{0,2}})[，,：: ]+"
        rf"(?P<check>{_CHECK}) *(?:data path|path|数据路径|路径) *(?:from |从)?"
        rf"(?P<a>{pin}) *(?: to |->|→|到) *(?P<b>{pin}) *[，,：:] *(?P<body>.+)",
        question.strip(),
        _FLAGS,
    )
    if not match:
        return None
    # Reuse the full-trace scope rules. Only the literal pin spans transfer.
    scoped = f"{match['scope']}, {match['check']} trace {match['a']} -> {match['b']}"
    plan = _inspection(scoped, stages)
    if not plan or plan["task"] != "path_trace":
        return None
    count = 1 + ("via" in plan) + ("to" in plan)
    fields = compile_path_question(match["body"], count=count)
    if not fields:
        return None
    schema = field_schema(fields, count)
    plan["sections"] = sections_for(schema, count)
    return plan, schema


def _short(text: str) -> dict[str, Any] | None:
    def match(pattern: str) -> re.Match[str] | None:
        return re.fullmatch(pattern, text, _FLAGS)

    if match(
        r"(?:highest (?:signal )?fanout (?:review|with receivers)|receivers of (?:the )?highest fanout (?:signal )?net|(?:扇出最[高大]的?(?:信号网|网络|网)(?:的|及其)?(?:接收端|负载分布|负载范围)|最高扇出网复核))"
    ):
        return dict(task="fanout_review")
    if m := match(
        rf"(?:(?:review (?:the )?worst (?:stored )?({_CHECK}) (?:data )?path|worst (?:stored )?({_CHECK}) (?:data )?path review)|(?:复核|详查)最差\s*({_CHECK})\s*(?:数据)?路径|最差\s*({_CHECK})\s*(?:数据)?路径(?:详查|复核))"
    ):
        return dict(task="critical_review", check=_check(m[1] or m[2] or m[3] or m[4]))
    if m := match(
        r"(?:region counts|overlap counts|区域重叠统计|区域统计)\s*(\[[-.0-9, ]+\])\s*(?:um|µm|μm|微米)"
    ):
        return dict(task="region_counts", bbox_um=m[1])
    if match(
        r"(?:哪个|哪条)(?:信号网|网|网络)(?:的)?扇出最(?:高|大)|(?:highest|largest) (?:signal )?fanout"
    ):
        return dict(task="fanout", limit="1")
    if m := match(
        rf"(?:扇出最[高大]的?前?\s*({_COUNT})\s*(?:个|条)?(?:信号网|网络|网)|(?:置放|放置)?包围盒面积最大的?前?\s*({_COUNT})\s*个?实例)"
    ):
        return dict(task="fanout" if m[1] else "largest", limit=m[1] or m[2])
    if m := match(rf"(?:网络|网)\s*{_NAME}\s*的?(?:接收端|负载分布|负载范围)"):
        return dict(task="receivers", name=m[1] or m[2])
    if m := match(rf"{_NAME}\s*(?:和|与)\s*{_NAME}\s*(?:的|有哪些|之间的)?共享信号网"):
        return dict(
            task="pair", name=m[1] or m[2], with_instance=m[3] or m[4], limit="10"
        )
    if m := match(rf"(?:离|距离)\s*{_NAME}\s*最近的?实例(?:是哪个)?"):
        return dict(task="nearest", name=m[1] or m[2], limit="1")
    if m := match(rf"top\s+({_COUNT})\s+(?:signal )?nets by (?:fanout|load count)"):
        return dict(task="fanout", limit=m[1])
    if m := match(
        rf"(?:top\s*({_COUNT})\s+(?:signal )?(fanout|largest instances|instances by bbox area)|(?:信号网)?(扇出|实例包围盒面积)(?:最大|最高)?前\s*({_COUNT})\s*(?:个|名|条)?)"
    ):
        kind = m[2] or m[3]
        return dict(
            task="fanout" if kind.lower() in ("fanout", "扇出") else "largest",
            limit=m[1] or m[4],
        )
    if m := match(
        rf"(?:nearest\s+({_COUNT})(?: instances)?\s+to |离\s*){_NAME}(?:\s*最近的?\s*({_COUNT})\s*个?实例)?"
    ):
        if bool(m[1]) == bool(m[4]) or (text.startswith("离") != bool(m[4])):
            return None
        return dict(task="nearest", limit=m[1] or m[4], name=m[2] or m[3])
    if m := match(rf"(?:receivers (?:of )?|接收端\s*|负载分布\s*){_NAME}"):
        return dict(task="receivers", name=m[1] or m[2])
    if m := match(
        rf"(?:shared (?:signal )?nets (?:between )?|共享信号网\s*){_NAME}(?:\s+and\s+|\s+|\s*和\s*){_NAME}"
    ):
        return dict(
            task="pair", name=m[1] or m[2], with_instance=m[3] or m[4], limit="10"
        )
    if m := match(
        rf"(?:native (?:signal )?pin counts(?: for)?|引脚统计|信号引脚数)\s*(\[.*\]|{_IDENT})"
    ):
        names = json.loads(m[1]) if m[1].startswith("[") else [m[1]]
        return dict(task="pin_counts", members=names)
    if m := match(
        rf"(?:worst (?:stored )?({_CHECK}) (?:path )?(?:endpoints|endpoint boxes)|最差\s*({_CHECK})\s*路径端点(?:位置)?)"
    ):
        return dict(task="path_map", check=_check(m[1] or m[2]))
    if m := match(
        rf"({_CHECK})\s*(?:path review|路径详查|路径复核)\s*(?:from |从)?{_NAME}\s*(?: to |->|→|到)\s*{_NAME}"
    ):
        return dict(
            task="path_review",
            check=_check(m[1]),
            startpoint=m[2] or m[3],
            endpoint=m[4] or m[5],
        )
    if m := match(
        rf"({_CHECK})\s*(?:peak (?:load|capacitance) (?:from )?|最大电容\s*(?:从)?)\s*{_NAME}\s*(?: to |->|→|到)\s*{_NAME}"
    ):
        return dict(
            task="peak_load",
            check=_check(m[1]),
            startpoint=m[2] or m[3],
            endpoint=m[4] or m[5],
        )
    if m := match(rf"(?:worst |最差\s*)({_CHECK})\s*(?:(?:path )?to |到\s*){_NAME}"):
        return dict(task="directed", check=_check(m[1]), endpoint=m[2] or m[3])
    return None


def _conditions(text: str) -> str:
    names = {
        "setup slack": "setup_slack_ns",
        "setup裕量": "setup_slack_ns",
        "建立裕量": "setup_slack_ns",
        "hold slack": "hold_slack_ns",
        "hold裕量": "hold_slack_ns",
        "保持裕量": "hold_slack_ns",
        "max fanout": "max_fanout",
        "最高扇出": "max_fanout",
        "receiving instances": "receiving_instance_count",
        "接收实例数": "receiving_instance_count",
        "added instances": "added_count",
        "新增实例数": "added_count",
        "removed instances": "removed_count",
        "移除实例数": "removed_count",
        "master changes": "master_changed_count",
        "换型实例数": "master_changed_count",
    }
    operators = {
        "≤": "<=",
        "≥": ">=",
        "至少": ">=",
        "不低于": ">=",
        "不超过": "<=",
        "至多": "<=",
        "小于": "<",
        "低于": "<",
        "大于": ">",
        "超过": ">",
        "等于": "=",
        "at least": ">=",
        "at most": "<=",
        "below": "<",
        "above": ">",
        "less than": "<",
        "more than": ">",
        "equals": "=",
    }
    words = "|".join(map(re.escape, operators))
    result = []
    for clause in re.split(r"\s*且\s*|\s+and\s+", text, flags=_FLAGS):
        m = re.fullmatch(
            rf"(.+?)\s*(>=|<=|=|>|<|{words})\s*(-?[0-9]+(?:\.[0-9]+)?)(?:\s*(ns|纳秒))?",
            clause,
            _FLAGS,
        )
        if not m:
            raise ValueError("expected a comparison")
        key = names.get(m[1].lower().replace(" 裕量", "裕量"))
        if not key or key.endswith("_ns") != bool(m[4]):
            raise ValueError("unknown field or wrong units")
        op = operators.get(m[2].lower(), m[2])
        result.append(key + op + m[3])
    return ",".join(result)


def compile_inspection(
    question: str,
    stages: Mapping[str, str],
    *,
    current: str | None = None,
    baseline: str | None = None,
) -> dict[str, str] | None:
    """Translate complete short requests only. Bind stage names exactly."""
    if (
        not isinstance(question, str)
        or len(question) > 4096
        or any(ord(c) < 32 for c in question)
    ):
        return None
    if (current is not None and current not in stages) or (
        baseline is not None
        and (not current or baseline not in stages or baseline == current)
    ):
        return None
    action = _inspection(question, stages)
    if action:
        return action
    if current:
        opts = stage_view.short(question.strip().rstrip("?？。"))
        if opts:
            try:
                return dict(
                    snapshot=stages[current], **selectors(opts.pop("task"), opts)
                )
            except ValueError:
                return None
    if report := stage_view.scoped(question, stages, current):
        return report
    return compile_measurement(
        question.strip().rstrip("?？。"), stages, current=current, baseline=baseline
    )


def _inspection(question: str, stages: Mapping[str, str]) -> dict[str, str] | None:
    text = re.sub("^" + _PROMPT, "", question.strip().rstrip("?？。"), flags=_FLAGS)
    # Human stage names only expand to explicitly bound canonical keys.
    if request := _trailing_link_scope(text, stages):
        return request
    labels = _LABELS
    for label, key in labels.items():
        if key in stages:
            text = re.sub(
                rf"^(从|从?(?:{_STAGE}|{'|'.join(labels)})\s*(?:→|到|->)\s*)?{label}(?=[ ，,：:→到-])",
                rf"\g<1>{key}",
                text,
            )
    text = re.sub(rf"^从(?={_STAGE}\s*到)", "", text)
    triple = re.fullmatch(
        rf"({_STAGE})\s*(?:->|→|到)\s*({_STAGE})\s*(?:->|→|到)\s*({_STAGE})[，,：: ]+(.+)",
        text,
    )
    pair = re.fullmatch(
        rf"({_STAGE})\s*(?:->|→|到| to )\s*({_STAGE})[，,：: ]+(.+)", text
    )
    single = re.fullmatch(rf"(?:at )?({_STAGE})[，,：: ]+(.+)", text)
    opts: dict[str, Any] | None = None
    try:
        if triple or pair:
            via = None
            if triple:
                start, via, end, request = triple.groups()
                if via not in stages or via in (start, end):
                    return None
            else:
                start, end, request = pair.groups()
            if start not in stages or end not in stages or stages[start] == stages[end]:
                return None
            if links := _link_request(request):
                opts = dict(links, to=stages[end])
            elif path_trace := _trace_request(request):
                opts = dict(path_trace, to=stages[end])
            elif trace := re.fullmatch(
                rf"({_CHECK})\s*(?:path history|路径变化|路径追踪)\s*(?:from |从)?{_NAME}\s*(?: to |->|→|到)\s*{_NAME}",
                request,
                _FLAGS,
            ):
                opts = dict(
                    task="path_history",
                    check=_check(trace[1]),
                    startpoint=trace[2] or trace[3],
                    endpoint=trace[4] or trace[5],
                    to=stages[end],
                )
            elif re.fullmatch(
                r"(?:inventory history|instance and net counts|各阶段实例和网数量|实例和网络数量变化|各阶段规模统计)",
                request,
                _FLAGS,
            ):
                opts = dict(task="inventory_history", to=stages[end])
            elif net := re.fullmatch(
                rf"(?:net history |网络变化\s*|网络追踪\s*){_NAME}", request, _FLAGS
            ):
                opts = dict(task="net_history", name=net[1] or net[2], to=stages[end])
            elif via:
                return None
            elif regression := re.fullmatch(
                rf"(?:检查|复核|review |check )?(?:({_CHECK})\s*)?(?:时序退化|时序劣化|timing regressions?)(?:\s*(?:前\s*({_COUNT})\s*条|top +({_COUNT})))?",
                request,
                _FLAGS,
            ):
                opts = dict(task="timing_regressions", to=stages[end])
                if regression[1]:
                    opts["check"] = _check(regression[1])
                if regression[2] or regression[3]:
                    if not regression[1]:
                        return None  # A pooled rank is not a separate rank per check.
                    opts["limit"] = regression[2] or regression[3]
            elif review := re.fullmatch(
                r"(?:stage review|review (?:the )?stage transition|阶段体检|阶段复核|做一次阶段体检)(?:[：:,，] *(.+))?",
                request,
                _FLAGS,
            ):
                opts = dict(task="stage_review", to=stages[end])
                if review[1]:
                    opts["criteria"] = _conditions(review[1])
            elif re.fullmatch(
                r"(?:instance )?turnover|实例增删(?:和换型)?|实例变化", request, _FLAGS
            ):
                opts = dict(task="turnover", to=stages[end])
            elif moved := re.fullmatch(
                rf"(?:实例\s*)?{_NAME}\s*(?:移动了多远|移动了多少|的位移)",
                request,
                _FLAGS,
            ):
                opts = dict(task="movement", to=stages[end], name=moved[1] or moved[2])
            elif m := re.fullmatch(
                rf"(?:movement (?:of )?|displacement (?:of )?|位移\s*){_NAME}",
                request,
                _FLAGS,
            ):
                opts = dict(task="movement", to=stages[end], name=m[1] or m[2])
            elif re.match(
                r"(?:is |are |setup|hold|建立|保持|最高扇出|新增实例数|移除实例数|换型实例数|接收实例数|master changes|max fanout|added instances|removed instances|receiving instances)",
                request,
                _FLAGS,
            ):
                terms = re.sub(r"^(?:is |are )|吗$", "", request, flags=_FLAGS)
                opts = dict(
                    task="stage_review", to=stages[end], criteria=_conditions(terms)
                )
            if opts and via:
                opts["via"] = stages[via]
        elif single and single[1] in stages:
            start = single[1]
            opts = (
                _link_request(single[2])
                or _trace_request(single[2])
                or _short(single[2])
                or stage_view.short(single[2])
            )
        else:
            return None
        if not opts:
            return None
        return dict(snapshot=stages[start], **selectors(opts.pop("task"), opts))
    except ValueError:
        return None


def _project(value: Any, schema: Mapping[str, Any]) -> Any:
    if not isinstance(schema, dict):
        raise ValueError("invalid output shape")
    kind = schema.get("type")
    if kind == "object" and isinstance(value, dict):
        props = schema.get("properties")
        if (
            not isinstance(props, dict)
            or not props
            or set(schema) - {"type", "properties", "required", "additionalProperties"}
            or schema.get("additionalProperties", False) is not False
            or not isinstance(schema.get("required", []), list)
            or any(
                not isinstance(key, str) or key not in props
                for key in schema.get("required", [])
            )
        ):
            raise ValueError("unsupported object contract")
        return {k: _project(value[k], v) for k, v in props.items()}
    if kind == "array" and isinstance(value, list) and set(schema) == {"type", "items"}:
        return [_project(v, schema["items"]) for v in value]
    if set(schema) == {"type"} and (
        (kind == "string" and isinstance(value, str))
        or (kind == "null" and value is None)
        or (kind == "integer" and type(value) is int)
        or (kind == "boolean" and type(value) is bool)
        or (kind == "number" and type(value) in (int, float) and math.isfinite(value))
    ):
        return value
    raise ValueError("unsupported contract or missing typed value")


def _native_plan(question, stages, current, schema, supplement, *, report=False):
    """Recognize only an entire fixed calculation. Never call a service."""
    if (
        supplement is not None
        or not isinstance(question, str)
        or len(question) > 4096
        or any(ord(c) < 32 for c in question)
    ):
        return None
    fields = {
        k + "_w": {"type": "number"}
        for k in ("internal", "switching", "leakage", "total")
    }
    pin_fields = {
        "x_um": {"type": "number"},
        "y_um": {"type": "number"},
        "orientation": {"type": "string"},
        "net": {"type": "string"},
    }
    if schema is not None or report:
        if (
            not isinstance(schema, dict)
            or schema.get("type") != "object"
            or schema.get("properties") not in (fields, pin_fields)
            or set(schema) - {"type", "properties", "required", "additionalProperties"}
            or schema.get("additionalProperties", False) is not False
        ):
            return None
        props = schema["properties"]
        required = schema.get("required", list(props))
        if (
            not isinstance(required, list)
            or not all(isinstance(k, str) for k in required)
            or sorted(required) != sorted(props)
        ):
            return None
    else:
        props = None
    stage = current
    text = question.strip().rstrip("?？。")
    if not report:
        text = re.sub("^" + _PROMPT, "", text, flags=_FLAGS)
        prefix = re.fullmatch(
            rf"(?:at )?({_STAGE}|{'|'.join(_LABELS)})[，,：: ]+(.+)", text
        )
        if prefix and prefix[1] in (*stages, *_LABELS):
            stage = _LABELS.get(prefix[1], prefix[1])
            text = prefix[2]
    else:
        text = text.removesuffix(".")
    if props in (None, pin_fields):
        if report:
            pin = re.fullmatch(
                rf"get the native getAvgXY block coordinates for macro pin {_NAME}, its parent orientation and connected net"
                r"[.] use native transformed geometry, not the local library pin shape"
                r'(?:[.] return \{"answer": [.]{3}\} using the supplied schema)?'
                r"(?:[.] names must retain hierarchy and bus indices)?",
                text,
                _FLAGS,
            )
        else:
            pin = re.fullmatch(
                rf"(?:native )?getAvgXY (?:of|for) macro pin {_NAME}", text, _FLAGS
            ) or re.fullmatch(
                rf"宏引脚\s*{_NAME}\s*的?原生坐标、方向和连接网", text, _FLAGS
            )
        if pin:
            name = pin[1] or pin[2]
            if (
                stage not in stages
                or not all(name.rsplit("/", 1))
                or "/" not in name
                or len(name.encode()) > 4096
            ):
                return None
            return dict(
                status="needs_analysis",
                operation="pin-engineering",
                stage=stage,
                options=dict(name=name),
            )
    if props == pin_fields:
        return None
    if report:
        # A structured host supplies the four-field contract. Keep all command
        # options and the original analysis basis explicit.
        match = re.fullmatch(
            rf"(?:run )?(?:native )?report_power -instances (?:with )?-format json -digits 9 for (?:instance|macro|cell) {_NAME} at ({_STAGE}) using (?:the )?original clock/RC(?: analysis)?"
            r"(?:[.] return (?:the report JSON values of )?internal, switching, leakage and total power in (?:W|watts))?"
            r'(?:[.] return \{"answer": [.]{3}\} using the supplied schema)?'
            r"(?:[.] names must retain hierarchy and bus indices)?",
            text,
            _FLAGS,
        )
        if not match:
            match = re.fullmatch(
                rf"(?:run )?(?:native )?report_power -instances {_NAME} -format json -digits 9 at ({_STAGE})(?: using (?:the )?original clock/RC(?: analysis)?)?",
                text,
                _FLAGS,
            )
        if not match:
            return None
        stage = match[3]
    else:
        match = re.fullmatch(
            rf"(?:实例|宏单元)\s*{_NAME}\s*的?功耗(?:是多少)?", text, _FLAGS
        )
        if not match:
            match = re.fullmatch(
                rf"(?:native )?power (?:of|for) (?:instance|macro|cell) {_NAME}",
                text,
                _FLAGS,
            )
        if not match:
            return None
    name = match[1] or match[2]
    if stage not in stages or not name.strip() or len(name.encode()) > 4096:
        return None
    return dict(
        status="needs_analysis",
        operation="instance-power",
        stage=stage,
        options=dict(name=name),
    )


def _directed_plan(args):
    query = selectors(
        "directed", {k: v for k, v in args.items() if k not in ("snapshot", "task")}
    )
    return dict(
        status="needs_analysis",
        stage=args["snapshot"],
        options={"to_pin": query["endpoint"]},
        check=query["check"],
    )


class StageSession(FactSession):
    """A result host binds one primary snapshot per stage, plus explicit supplements."""

    def __init__(
        self,
        client: EdaAiClient,
        stages: Mapping[str, str],
        *,
        current: str | None = None,
        baseline: str | None = None,
        supplements: Mapping[str, str] | None = None,
        capacity: int = 32,
    ):
        if (
            not stages
            or len(set(stages.values())) != len(stages)
            or any(not re.fullmatch(_STAGE, k) for k in stages)
        ):
            raise ValueError("expected distinct stage snapshots")
        if current is not None and current not in stages:
            raise ValueError("current must be a bound stage")
        if baseline is not None and (
            not current or baseline not in stages or baseline == current
        ):
            raise ValueError("baseline requires a different bound current stage")
        self.current = current
        self.baseline = baseline
        self.stages = dict(stages)
        self.supplements = dict(supplements or {})
        if set(stages) & self.supplements.keys() or set(stages.values()) & set(
            self.supplements.values()
        ):
            raise ValueError("supplement conflicts with primary binding")
        super().__init__(client, {**stages, **self.supplements}, capacity=capacity)
        self._identities = {sid: {"stage": key} for key, sid in stages.items()}
        self._identities.update({sid: {} for sid in self.supplements.values()})

    @classmethod
    def from_run(
        cls,
        client: EdaAiClient,
        run_id: str,
        stages: list[str],
        *,
        current: str | None = None,
        baseline: str | None = None,
        design_id: str | None = None,
        revision_id: str | None = None,
        capacity: int = 32,
    ) -> StageSession:
        """Pin one unambiguous original flow snapshot per named stage."""
        from .client import EdaAiError

        expected = {"run_id": run_id}
        for key, value in (("design_id", design_id), ("revision_id", revision_id)):
            if value is not None:
                expected[key] = value
        if (
            not isinstance(stages, list)
            or not stages
            or any(
                not isinstance(s, str) or not re.fullmatch(_STAGE, s) for s in stages
            )
            or len(set(stages)) != len(stages)
            or any(not isinstance(v, str) or not v.strip() for v in expected.values())
        ):
            raise ValueError("expected a run and distinct stage names")
        snapshots = {}
        identity = {}
        keys = ("design_id", "revision_id", "run_id", "stage", "snapshot_id")
        for stage in stages:
            reply = client.resolve_scope(**expected, stage=stage, origin="flow")
            try:
                scope = reply["scope"]
                if (
                    reply["contract_version"] != "0.2"
                    or reply["tool"] != "resolve_scope"
                    or reply["status"] != "available"
                    or reply["missing"] != []
                    or not isinstance(scope, dict)
                    or scope != reply["data"]["snapshot"]
                    or reply["data"]["candidates"] != [scope]
                    or any(
                        not isinstance(scope[k], str) or not scope[k].strip()
                        for k in keys
                    )
                    or scope["stage"] != stage
                    or any(scope[k] != v for k, v in expected.items())
                    or scope["snapshot_id"] in identity
                ):
                    raise ValueError
            except (KeyError, TypeError, ValueError) as exc:
                if isinstance(reply, dict) and reply.get("status") == "not_found":
                    raise EdaAiError(
                        f"no original {stage} snapshot for run {run_id!r}. "
                        "Use the registered parent flow run ID and check that the requested stage was imported."
                    ) from exc
                raise EdaAiError(
                    f"expected a unique matching flow snapshot for {stage}"
                ) from exc
            expected.update(
                design_id=scope["design_id"], revision_id=scope["revision_id"]
            )
            snapshots[stage] = sid = scope["snapshot_id"]
            identity[sid] = {k: scope[k] for k in keys}
        session = cls(
            client, snapshots, current=current, baseline=baseline, capacity=capacity
        )
        session._identities = identity
        return session

    @classmethod
    def for_question(
        cls,
        client: EdaAiClient,
        run_id: str,
        question: str,
        *,
        current: str | None = None,
        baseline: str | None = None,
    ) -> StageSession:
        """Resolve only unambiguous stored questions, before reading any facts."""
        labels = {s: s for s in FLOW_STAGES}
        for name in (current, baseline):
            if name is not None:
                if not isinstance(name, str) or not re.fullmatch(_STAGE, name):
                    raise ValueError("invalid stage name")
                labels[name] = name
        exact = _path_fields(question, labels)
        plan = (
            exact[0]
            if exact
            else compile_inspection(
                question, labels, current=current, baseline=baseline
            )
        )
        if not plan:
            raise ValueError(
                "name a stage in a complete stored read (e.g. 'place clocks') "
                "or supply explicit stages or snapshot IDs for investigation"
            )
        stages = [plan[k] for k in ("snapshot", "via", "to") if k in plan]
        if current is not None:
            bound = [baseline, current] if baseline is not None else [current]
            if stages[-1] != current or not set(stages).issubset(bound):
                raise ValueError("question conflicts with the selected stages")
            stages = bound
        return cls.from_run(client, run_id, stages, current=current, baseline=baseline)

    def pinned_scopes(self) -> list[dict[str, str]]:
        """Copy original flow identities in stage order for downstream validation."""
        fields = {"snapshot_id", "stage", "run_id", "design_id", "revision_id"}
        rows = []
        for stage, sid in self.stages.items():
            identity = self._identities.get(sid, {})
            if (
                set(identity) != fields
                or identity["snapshot_id"] != sid
                or identity["stage"] != stage
            ):
                raise ValueError("expected original flow scopes pinned by from_run")
            rows.append(dict(identity))
        return rows

    def brief(
        self,
        stage: str,
        *,
        fields: str | None = None,
        schema: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """One report, loading only sections required by the caller's contract."""
        if fields is not None and schema is not None:
            raise ValueError("choose fields or schema")
        sections = "inventory,core,clocks,max,min"
        if fields is not None:
            if not isinstance(fields, str):
                raise ValueError("expected comma-separated field names")
            sections = stage_view.sections_for(fields)
        if schema is not None:
            props = schema.get("properties")
            if not isinstance(props, dict) or schema.get("type") != "object":
                raise ValueError("expected an object schema")
            sections = stage_view.sections_for(set(props) - {"evidence_ids"})
        result = self.inspect(
            dict(snapshot=stage, task="stage_facts", sections=sections), schema=schema
        )
        return stage_view.project(result, fields) if fields is not None else result

    def select_brief(
        self,
        receipt: str,
        *,
        fields: str | None = None,
        schema: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Reshape a retained report without resolving a run or reading a service."""
        if (fields is None) == (schema is None):
            raise ValueError("choose fields or schema")
        result = self.replay(self.proof(receipt), receipt=receipt)
        if result["task"] != "stage_facts":
            raise ValueError("expected a stage report")
        if fields is not None:
            return stage_view.project(result, fields)
        if result["status"] != "available":
            return result
        return _shape(result, dict(result["answer"]), schema)

    def links(
        self,
        stages: list[str],
        *,
        kind: str,
        name: str,
        with_instance: str | None = None,
        limit: int = 3,
        fields: str | None = None,
        schema: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """One stored connectivity review in caller-specified stage order."""
        from .link_view import project_links

        if (
            not isinstance(stages, list)
            or not 1 <= len(stages) <= 3
            or any(not isinstance(s, str) or s not in self.stages for s in stages)
            or len(set(stages)) != len(stages)
            or kind not in ("instance", "macro", "net", "shared")
            or (fields is not None and schema is not None)
        ):
            raise ValueError(
                "select one connectivity kind and one to three distinct bound stages"
            )
        keys = ("snapshot", "via", "to") if len(stages) == 3 else ("snapshot", "to")
        args = dict(zip(keys, stages))
        if with_instance is not None:
            args["with_instance"] = with_instance
        result = self.call(dict(args, task=kind + "_links", name=name, limit=limit))
        return project_links(result, int(limit), fields=fields, schema=schema)

    def select_links(
        self,
        receipt: str,
        *,
        fields: str | None = None,
        schema: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Use retained proof for a follow-up without a service or model call."""
        from .link_view import project_links

        packet = self.proof(receipt)
        result = self.replay(packet, receipt=receipt)
        limit = int(packet["data"]["selectors"].get("limit", "3"))
        return project_links(result, limit, fields=fields, schema=schema)

    def _examples(self, question: str) -> list[str]:
        """Syntax hints only. Never guess the intended binding or execute a suggestion."""
        cn = isinstance(question, str) and bool(re.search(r"[一-鿿]", question[:4096]))
        labels = list(self.stages)
        first = self.current or labels[0]
        if isinstance(question, str) and re.search(
            r"grid (?:cell|overflow)|routing hotspots?|网格|拥塞热点",
            question[:4096],
            _FLAGS,
        ):
            stage = "global_route" if "global_route" in labels else first
            return [
                stage
                + (" M2-M5 网格溢出排名前3个" if cn else " M2-M5 grid overflow top 3"),
                stage
                + (" M2,M5 拥塞热点前3个" if cn else " M2,M5 routing hotspots top 3"),
            ]
        examples = [
            first + (" 阶段概览" if cn else " stage brief"),
            first
            + (" 复核最差建立路径" if cn else " review the worst stored setup path"),
        ]
        examples.append(
            first
            + (
                " 实例总数和最差建立裕量是多少？"
                if cn
                else " instance count and worst setup slack"
            )
        )
        if len(labels) > 1:
            origin, target = (
                (self.baseline, self.current)
                if self.baseline and self.current
                else labels[:2]
            )
            prefix = origin + " -> " + target + " "
            if isinstance(question, str) and re.search(
                r"时序退化|时序劣化|timing regression", question[:4096], _FLAGS
            ):
                return [prefix + ("检查时序退化" if cn else "timing regressions")]
            examples.append(prefix + ("阶段体检" if cn else "stage review"))
            examples.append(
                prefix
                + (
                    "建立裕量 < 0 ns 且 最高扇出 ≥ 50"
                    if cn
                    else "setup slack < 0 ns and max fanout >= 50"
                )
            )
        else:
            examples.append(
                first + (" 最高扇出网复核" if cn else " highest fanout review")
            )
        return examples

    def ask(
        self,
        question: str,
        *,
        schema: Mapping[str, Any] | None = None,
        supplement: str | None = None,
    ) -> dict[str, Any]:
        args = self._question(question, schema=schema, supplement=supplement)
        if "path_schema" in args:
            return self.inspect(args["read"], schema=args["path_schema"])
        if "task" not in args:
            return args
        return self.inspect(args, schema=schema, supplement=supplement)

    def _question(
        self, question: str, *, schema=None, supplement=None
    ) -> dict[str, Any]:
        if schema is None and supplement is None:
            if exact := _path_fields(question, {s: s for s in self.stages}):
                return dict(read=exact[0], path_schema=exact[1])
        plan = _native_plan(question, self.stages, self.current, schema, supplement)
        if plan:
            return plan
        args = compile_inspection(
            question,
            {s: s for s in self.stages},
            current=self.current,
            baseline=self.baseline,
        )
        if not args:
            return dict(
                status="needs_investigation",
                reason="unrecognized request or stage",
                examples=self._examples(question),
            )
        if args["task"] == "directed" and supplement is None:
            return _directed_plan(args)
        return args

    @staticmethod
    def _finish(arguments, result):
        if (
            arguments["task"] == "pair"
            and result["status"] == "available"
            and result["answer"]["examples_truncated"]
        ):
            return dict(
                result, status="needs_investigation", reason="shared net list truncated"
            )
        return result

    def select_timing_gaps(
        self, receipt: str, *, check: str, side: str = "after"
    ) -> list[dict[str, Any]]:
        """List unmatched negative rows in an already verified comparison. No I/O."""
        if side not in ("before", "after") or check not in ("setup", "hold"):
            raise ValueError("select a side and a single timing check")
        packet = self.proof(receipt)
        if (
            packet["status"] != "available"
            or packet["data"]["selectors"]["task"] != "timing_regressions"
            or check not in packet["data"]["answer"]["checks"]
        ):
            raise ValueError(
                "expected a complete timing comparison covering this check"
            )
        return packet["data"]["proof"][side + ".sample"]["negative_gaps"][check]

    def path_reader(
        self,
        stages: list[str],
        *,
        startpoint: str,
        endpoint: str,
        check: str,
        supplements: Mapping[str, str] | None = None,
    ):
        """Bind an exact path once. Expose just field selection to the caller."""
        from .path_view import PathReader

        return PathReader(
            self,
            stages,
            startpoint=startpoint,
            endpoint=endpoint,
            check=check,
            supplements=supplements,
        )

    def trace(
        self,
        stages: list[str],
        *,
        startpoint: str,
        endpoint: str,
        check: str,
        sections: str | None = None,
        fields: str | None = None,
        schema: Mapping[str, Any] | None = None,
        supplements: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """One ordered observation. A missing stage never triggers execution."""
        if (
            not isinstance(stages, list)
            or not 1 <= len(stages) <= 3
            or any(not isinstance(x, str) or x not in self.stages for x in stages)
            or len(set(stages)) != len(stages)
        ):
            raise ValueError("select one to three distinct bound stages")
        from .path_view import DEFAULT, field_schema

        if fields is not None:
            if schema is not None:
                raise ValueError("choose fields or schema")
            schema = field_schema(fields, len(stages))
        if sections is not None and schema is not None:
            raise ValueError("choose sections or schema")
        supplements = {} if supplements is None else dict(supplements)
        if set(supplements) - set(stages) or any(
            v not in self.supplements for v in supplements.values()
        ):
            raise ValueError("expected a bound supplement for each specified stage")
        args = dict(
            task="path_trace",
            check=check,
            startpoint=startpoint,
            endpoint=endpoint,
            sections=DEFAULT if sections is None else sections,
        )
        keys = ("snapshot", "via", "to") if len(stages) == 3 else ("snapshot", "to")
        for key, stage in zip(keys, stages):
            args[key] = stage
            if stage in supplements:
                args["timing" if key == "snapshot" else key + "_timing"] = supplements[
                    stage
                ]
        return self.inspect(args, schema=schema)

    def mentions(
        self, question: str, *, kind: str = "instance", stage: str | None = None
    ) -> dict[str, Any]:
        """Locate literal names in one bound stage. Never select or execute a task."""
        from .mentions import mentions

        bound = self.current if stage is None else stage
        if not bound or bound not in self.stages:
            raise ValueError("bind an explicit stage or current stage")
        return mentions(self.client, self.stages[bound], bound, question, kind)

    def prepare(self, question: str) -> dict[str, Any]:
        """Return at most one first read, always labeled for investigation."""
        from .preparation import prepare_evidence

        if self.current:
            plan = prepare_measurements(
                question,
                {s: s for s in self.stages},
                current=self.current,
                baseline=self.baseline,
            )
            if plan:
                return dict(status="needs_investigation", evidence=self.call(plan))
            # Named objects, paths and micrometre regions have narrower evidence.
            plan = prepare_evidence(
                question,
                dict.fromkeys(("timing", "physical"), self.current),
                stage=self.current,
            )
            if plan:
                return dict(status="needs_investigation", evidence=self.call(plan))
            return dict(status="needs_investigation", reason="no scoped suggestion")
        plans = [
            plan
            for s in self.stages
            if (
                plan := prepare_evidence(
                    question, {"timing": s, "physical": s}, stage=s
                )
            )
        ]
        if len(plans) != 1:
            return dict(status="needs_investigation", reason="no unique starting read")
        return dict(status="needs_investigation", evidence=self.call(plans[0]))

    def report(
        self,
        question: str,
        schema: Mapping[str, Any],
        *,
        supplement: str | None = None,
        path_check: str | None = None,
        stage_order: list[str] | None = None,
    ) -> dict[str, Any]:
        """Use only for a fixed canonical report contract. Free text goes to ask."""
        from .reports import compile_report, path_report

        if path_check is not None:
            if supplement is not None:
                raise ValueError(
                    "a stored path report cannot use a directed supplement"
                )
            args = path_report(
                question,
                {s: s for s in self.stages},
                schema,
                current=self.current,
                check=path_check,
                order=stage_order,
            )
            if args is None:
                return dict(
                    status="needs_investigation",
                    reason="unknown path contract or inconsistent stage binding",
                )
            return self.inspect(args, schema=schema)
        if stage_order is not None:
            raise ValueError("stage_order requires path_check")

        plan = _native_plan(
            question, self.stages, self.current, schema, supplement, report=True
        )
        if plan:
            return plan
        args = compile_report(
            question, {s: s for s in self.stages}, schema, current=self.current
        )
        if not args:
            return dict(
                status="needs_investigation", reason="unrecognized report contract"
            )
        return self.inspect(args, schema=schema, supplement=supplement)

    def inspect(
        self,
        arguments: Mapping[str, Any],
        *,
        schema: Mapping[str, Any] | None = None,
        supplement: str | None = None,
    ) -> dict[str, Any]:
        """One named report. A directed request can return a plan, never execute it."""
        args = dict(arguments)
        start = args.get("snapshot")
        if any(
            args.get(k, start) not in self.stages for k in ("snapshot", "via", "to")
        ):
            raise ValueError("expected bound stage")
        if supplement is not None:
            if (
                args.get("task") != "directed"
                or supplement not in self.supplements
                or "timing" in args
            ):
                raise ValueError("expected one explicit endpoint supplement")
            args["timing"] = supplement
        task = args.get("task")
        if task == "directed" and "timing" not in args:
            return _directed_plan(args)
        if task == "path_trace" and schema is not None:
            from .path_view import project_trace, sections_for

            args["sections"] = sections_for(
                schema, 1 + ("via" in args) + ("to" in args)
            )
            return project_trace(self.call(args), schema)
        result = self._finish(args, self.call(args))
        if result["status"] != "available":
            return result
        if task.endswith("_links") and schema is not None:
            from .link_view import project_links

            return project_links(result, int(args.get("limit", 3)), schema=schema)
        fields = dict(result["answer"])
        if task == "pair":
            fields.update(
                shared_net_names=fields["examples"],
                shared_net_count=fields["indexed_shared_signal_nets"],
                first_bbox_um=fields["left"]["bbox_um"],
                second_bbox_um=fields["right"]["bbox_um"],
            )
        if schema is None:
            return result
        if task == "grid_rank" and int(args.get("limit", 1)) == 1:
            fields.update(fields["cells"][0])
        if task in ("movement", "turnover"):
            for key, val in list(fields.items()):
                for prefix, stage in (("from_", start), ("to_", args["to"])):
                    if key.startswith(prefix):
                        fields[stage + "_" + key[len(prefix) :]] = val
        return _shape(result, fields, schema)


def _shape(result, fields, schema):
    fields["evidence_ids"] = [result["receipt"]]
    try:
        answer = _project(fields, schema)
    except (KeyError, ValueError, TypeError):
        return dict(
            status="needs_investigation",
            receipt=result["receipt"],
            reason="output contract not satisfied",
        )
    return dict(result, answer=answer)
