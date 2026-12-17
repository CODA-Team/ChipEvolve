"""Select validated fields from one pinned, bounded connectivity report."""

from __future__ import annotations

from typing import Any, Mapping

from .inspections import _project


def _obj(**props):
    return dict(type="object", properties=props)


def _array(item):
    return dict(type="array", items=item)


_S = dict(type="string")
_N = dict(type="integer")
_B = dict(type="boolean")
_R = dict(type="number")
_COMMON = dict(stage=_S, name=_S)
_CELL = dict(
    **_COMMON,
    master=_S,
    orientation=_S,
    is_macro=_B,
    bbox_um=_array(_R),
    signal_pin_count=_N,
    distinct_signal_net_count=_N,
    signal_net_count=_N,
    input_pin_count=_N,
    output_net_count=_N,
    unconnected_signal_pin_count=_N,
    pins=_array(_obj(pin=_S, net=_S)),
    nets=_array(_obj(name=_S, load_count=_N, receiving_macro_count=_N)),
)
_NET = dict(
    **_COMMON,
    load_count=_N,
    drivers=_array(_S),
    instance_count=_N,
    macro_count=_N,
    receiving_macro_count=_N,
    standard_cell_count=_N,
    first_macros=_array(_S),
    last_macros=_array(_S),
    bbox_um=_array(_R),
)
_PAIR = dict(
    **_COMMON,
    with_instance=_S,
    distance_um=_R,
    shared_net_count=_N,
    first_shared_nets=_array(_S),
)


def _layout(task, limit):
    if task in ("instance_links", "macro_links"):
        return _CELL, dict(unchanged=_B, compared_fields=_array(_S))
    if task == "net_links":
        props = dict(_NET)
        if limit >= 3:
            props.update(first_three_macros=_array(_S), last_three_macros=_array(_S))
        return props, dict(load_change=_N)
    if task == "shared_links":
        props = dict(_PAIR)
        if limit >= 3:
            props.update(first_three_shared_nets=_array(_S))
        return props, {}
    raise ValueError("expected a connectivity report")


def _row(row, limit):
    values = dict(row)
    if "distinct_signal_net_count" in row:
        values["signal_net_count"] = row["distinct_signal_net_count"]
    if "macro_count" in row:
        values["receiving_macro_count"] = row["macro_count"]
        if limit >= 3:
            values.update(
                first_three_macros=row["first_macros"][:3],
                last_three_macros=row["last_macros"][-3:],
            )
    if "first_shared_nets" in row and limit >= 3:
        values["first_three_shared_nets"] = row["first_shared_nets"][:3]
    return values


def _shape(schema, layout):
    """Check selections even when the actual array is empty."""
    if not isinstance(schema, dict) or schema.get("type") != layout["type"]:
        raise ValueError
    if layout["type"] == "object":
        props = schema["properties"]
        required = schema.get("required", [])
        if (
            not isinstance(props, dict)
            or not props
            or set(schema) - {"type", "properties", "required", "additionalProperties"}
            or schema.get("additionalProperties", False) is not False
            or not isinstance(required, list)
            or any(not isinstance(k, str) or k not in props for k in required)
        ):
            raise ValueError
        fields = {k: _shape(v, layout["properties"][k]) for k, v in props.items()}
        return dict(schema, properties=fields)
    if layout["type"] == "array":
        if set(schema) != {"type", "items"}:
            raise ValueError
        if schema["items"] == {} and layout["items"] == _S:
            return dict(schema, items=_S)
        return dict(schema, items=_shape(schema["items"], layout["items"]))
    if schema != layout and not (schema == _R and layout == _N):
        raise ValueError
    return schema


def _projection(row, totals, stages, schema):
    if stages is None:
        layout = dict(row)
    else:
        layout = dict(totals, stages=_array(_obj(**row)))
        for stage in stages:
            layout.setdefault(stage, _obj(**row))
    layout["evidence_ids"] = _array(_S)
    return _shape(schema, _obj(**layout))


def link_schema(plan, schema):
    """Retain validated name types when exporting a certified link projection."""
    row, totals = _layout(plan["task"], int(plan.get("limit", 3)))
    stages = None
    if "to" in plan:
        stages = [plan[k] for k in ("snapshot", "via", "to") if k in plan]
    return _projection(row, totals, stages, schema)


def project_links(
    result: dict,
    limit: int,
    *,
    fields: str | None = None,
    schema: Mapping[str, Any] | None = None,
) -> dict:
    row, totals = _layout(result["task"], limit)
    if fields is not None and schema is not None:
        raise ValueError("choose fields or schema")
    if result["status"] != "available" or (fields is None and schema is None):
        return result
    try:
        answer = result["answer"]
        multi = "stages" in answer
        if multi:
            rows = [_row(r, limit) for r in answer["stages"]]
            values = dict(answer, stages=rows)
            stages = [r["stage"] for r in rows]
            for r in rows:
                key = r["stage"]
                if key not in totals and key not in ("stages", "evidence_ids"):
                    values[key] = r
        else:
            values = _row(answer, limit)
            stages = None
        values["evidence_ids"] = [result["receipt"]]
        if fields is not None:
            names = fields.split(",")
            if len(names) != len(set(names)) or not all(names):
                raise ValueError
            if multi:
                summary = {k: totals[k] for k in names if k in totals}
                chosen = {k: row[k] for k in names if k not in totals}
                if chosen:
                    summary["stages"] = _array(_obj(**{"stage": _S, **chosen}))
                schema = _obj(**summary)
            else:
                schema = _obj(**{k: row[k] for k in names})
        selected = _project(values, _projection(row, totals, stages, schema))
    except (KeyError, ValueError, TypeError, AttributeError):
        return dict(
            status="needs_investigation",
            receipt=result["receipt"],
            reason="connectivity output contract not satisfied",
        )
    return dict(result, answer=selected)
