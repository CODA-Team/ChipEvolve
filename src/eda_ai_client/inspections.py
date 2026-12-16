"""Stage-scoped reads and a small typed output projector. Never submit work on read."""

from __future__ import annotations

import json
import math
import re
from typing import Any, Mapping

from .client import EdaAiClient
from .facts import FactSession, selectors
from .preparation import _IDENT

_COUNT = r"(?:10|[1-9])"
_CHECK = r"(?:setup|hold|建立|保持)"
_STAGE = r"[a-zA-Z][a-zA-Z0-9_]*"
_NAME = rf'(?:"([^"\n]+)"|({_IDENT}))'
_FLAGS = re.I | re.ASCII
_PROMPT = (
    r"(?:please |show (?:me )?|list |give (?:me )?|请|查询|列出|帮我查|查一下|看看)?"
)


def _check(value: str) -> str:
    return {"建立": "setup", "保持": "hold"}.get(value, value.lower())


def _short(text: str) -> dict[str, Any] | None:
    def match(pattern: str) -> re.Match[str] | None:
        return re.fullmatch(pattern, text, _FLAGS)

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


def compile_inspection(
    question: str, stages: Mapping[str, str]
) -> dict[str, str] | None:
    """Translate complete short requests only. Bind stage names exactly."""
    if (
        not isinstance(question, str)
        or len(question) > 4096
        or any(ord(c) < 32 for c in question)
    ):
        return None
    text = re.sub("^" + _PROMPT, "", question.strip().rstrip("?？。"), flags=_FLAGS)
    # Human stage names only expand to explicitly bound canonical keys.
    labels = {
        "全局布线": "global_route",
        "详细布线": "detailed_route",
        "布局": "place",
        "布图规划": "floorplan",
    }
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
            if trace := re.fullmatch(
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
            elif net := re.fullmatch(
                rf"(?:net history |网络变化\s*|网络追踪\s*){_NAME}", request, _FLAGS
            ):
                opts = dict(task="net_history", name=net[1] or net[2], to=stages[end])
            elif via:
                return None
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
            if opts and via:
                opts["via"] = stages[via]
        elif single and single[1] in stages:
            start = single[1]
            opts = _short(single[2])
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


class StageSession(FactSession):
    """A result host binds one primary snapshot per stage, plus explicit supplements."""

    def __init__(
        self,
        client: EdaAiClient,
        stages: Mapping[str, str],
        *,
        supplements: Mapping[str, str] | None = None,
        capacity: int = 32,
    ):
        if (
            not stages
            or len(set(stages.values())) != len(stages)
            or any(not re.fullmatch(_STAGE, k) for k in stages)
        ):
            raise ValueError("expected distinct stage snapshots")
        self.stages = dict(stages)
        self.supplements = dict(supplements or {})
        if set(stages) & self.supplements.keys() or set(stages.values()) & set(
            self.supplements.values()
        ):
            raise ValueError("supplement conflicts with primary binding")
        super().__init__(client, {**stages, **self.supplements}, capacity=capacity)
        self._identities = {sid: {"stage": key} for key, sid in stages.items()}
        self._identities.update({sid: {} for sid in self.supplements.values()})

    def ask(
        self,
        question: str,
        *,
        schema: Mapping[str, Any] | None = None,
        supplement: str | None = None,
    ) -> dict[str, Any]:
        args = compile_inspection(question, {s: s for s in self.stages})
        if not args:
            return dict(
                status="needs_investigation", reason="unrecognized request or stage"
            )
        return self.inspect(args, schema=schema, supplement=supplement)

    def prepare(self, question: str) -> dict[str, Any]:
        """Return at most one first read, always labeled for investigation."""
        from .preparation import prepare_evidence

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
        self, question: str, schema: Mapping[str, Any], *, supplement: str | None = None
    ) -> dict[str, Any]:
        """Use only for a fixed canonical report contract. Free text goes to ask."""
        from .reports import compile_report

        args = compile_report(question, {s: s for s in self.stages}, schema)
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
            query = selectors(
                task, {k: v for k, v in args.items() if k not in ("snapshot", "task")}
            )
            return dict(
                status="needs_analysis",
                stage=start,
                options={"to_pin": query["endpoint"]},
                check=query["check"],
            )
        result = self.call(args)
        if result["status"] != "available":
            return result
        fields = dict(result["answer"])
        if task == "pair":
            if fields["examples_truncated"]:
                return dict(
                    result,
                    status="needs_investigation",
                    reason="shared net list truncated",
                )
            fields.update(
                shared_net_names=fields["examples"],
                shared_net_count=fields["indexed_shared_signal_nets"],
                first_bbox_um=fields["left"]["bbox_um"],
                second_bbox_um=fields["right"]["bbox_um"],
            )
        if schema is None:
            return result
        if task in ("movement", "turnover"):
            for key, val in list(fields.items()):
                for prefix, stage in (("from_", start), ("to_", args["to"])):
                    if key.startswith(prefix):
                        fields[stage + "_" + key[len(prefix) :]] = val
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
