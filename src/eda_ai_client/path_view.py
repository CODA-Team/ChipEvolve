"""Select trace evidence before reading, then check the actual output types."""

from __future__ import annotations

from typing import Any, Mapping

from .inspections import _project

DEFAULT = "pins,peaks,footprint,increments"
_FIELDS = {
    "timing": dict(
        group="",
        corner="",
        stage="",
        source="",
        ideal_clocks=False,
        parasitic_mode="",
        slack_ns=0.0,
        arrival_ns=0.0,
        required_ns=0.0,
    ),
    "pins": {"data_pin_names": [""]},
    "peaks": dict(
        max_slew_pin="", max_slew_ns=0.0, max_capacitance_pin="", max_capacitance_ff=0.0
    ),
    "footprint": dict(instance_count=0, macro_count=0, net_count=0, bbox_um=[0.0]),
    "increments": dict(
        cell_increment_ns=0.0,
        wire_increment_ns=0.0,
        largest_increment_ns=0.0,
        from_pin="",
        to_pin="",
    ),
}


def _fields(answer: dict, receipt: str):
    common = {k: answer[k] for k in ("startpoint", "endpoint", "check")}
    rows = [dict(row, **common) for row in answer["stages"]]
    fields = dict(answer, stages=rows, evidence_ids=[receipt])
    if len(rows) == 1:
        fields.update(rows[0])
    return fields


def _shape(count):
    # Type witnesses only. No value here may be used to fill an actual report.
    row = {
        name: value for section in _FIELDS.values() for name, value in section.items()
    }
    shape = dict(startpoint="", endpoint="", check="", stages=[row] * count)
    if count > 1:
        shape.update(slack_change_ns=0.0, domain="")
    return _fields(shape, "")


def _type(value):
    if isinstance(value, list):
        return dict(type="array", items=_type(value[0]))
    return dict(
        type={float: "number", str: "string", int: "integer", bool: "boolean"}[
            type(value)
        ]
    )


def field_schema(fields: str, count: int) -> dict:
    """Keep stage identities on multi-stage scalar reads."""
    keys = fields.split(",")
    root = _shape(count)
    row = root["stages"][0]
    if len(set(keys)) != len(keys) or any(
        k == "stages" or k not in root and k not in row for k in keys
    ):
        raise ValueError("expected distinct trace field names")
    props = {k: _type(root[k]) for k in keys if k in root}
    nested = {k: _type(row[k]) for k in keys if k not in root}
    if nested:
        props["stages"] = dict(
            type="array",
            items=dict(type="object", properties={"stage": _type(""), **nested}),
        )
    return dict(type="object", properties=props)


def sections_for(schema: Mapping[str, Any], count: int) -> str:
    """Reject unsupported shapes before reading or submitting."""
    try:
        projected = _project(_shape(count), schema)
        requested = set(projected)
        if "stages" in projected:
            requested.update(projected["stages"][0])
    except (KeyError, ValueError, TypeError, IndexError) as exc:
        raise ValueError("unsupported path output contract") from exc
    return (
        ",".join(
            k for k, v in _FIELDS.items() if k != "timing" and requested.intersection(v)
        )
        or "timing"
    )


def project_trace(result: dict, schema: Mapping[str, Any] | None) -> dict:
    if schema is None or result.get("status") != "available":
        return result
    try:
        out = _project(_fields(result["answer"], result["receipt"]), schema)
    except (KeyError, TypeError, ValueError, IndexError):
        return dict(
            status="needs_investigation",
            reason="path output contract not satisfied",
            receipt=result.get("receipt"),
        )
    return dict(result, answer=out)


class PathReader:
    """One read-only path chosen by the host. Model input cannot change the scope."""

    def __init__(
        self, session, stages, *, startpoint, endpoint, check, supplements=None
    ):
        from .facts import selectors

        if (
            not isinstance(stages, list)
            or not 1 <= len(stages) <= 3
            or any(not isinstance(s, str) or s not in session.stages for s in stages)
            or len(set(stages)) != len(stages)
        ):
            raise ValueError("select one to three distinct bound stages")
        self._session = session
        self._stages = list(stages)
        self._path = dict(startpoint=startpoint, endpoint=endpoint, check=check)
        selectors("path_trace", self._path)
        self._supplements = dict(supplements or {})
        if set(self._supplements) - set(stages) or any(
            v not in session.supplements for v in self._supplements.values()
        ):
            raise ValueError("expected bound supplements")

    def tool(self) -> dict[str, Any]:
        names = [name for group in _FIELDS.values() for name in group]
        if len(self._stages) > 1:
            names.remove("stage")
            names.append("slack_change_ns")
        fields = dict(type="array", items=dict(type="string", enum=names))
        return dict(
            type="function",
            name="read_path",
            strict=True,
            description="Stored observations only. Return fields=[] for actions, causes, advice "
            "or any unsupported request. Otherwise select only explicitly requested fields. "
            "Per-stage slack_ns. Only explicit last-minus-first differences use slack_change_ns.",
            parameters=dict(
                type="object",
                properties={"fields": fields},
                required=["fields"],
                additionalProperties=False,
            ),
        )

    def call(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        fields = arguments.get("fields")
        names = self.tool()["parameters"]["properties"]["fields"]["items"]["enum"]
        if (
            set(arguments) != {"fields"}
            or not isinstance(fields, list)
            or any(not isinstance(k, str) or k not in names for k in fields)
        ):
            raise ValueError("expected only field names for the selected path")
        if not fields:
            return dict(
                status="needs_investigation", reason="no supported path fields selected"
            )
        result = self._session.trace(
            self._stages,
            **self._path,
            supplements=self._supplements,
            fields=",".join(fields),
        )
        return dict(status="needs_investigation", evidence=result)
