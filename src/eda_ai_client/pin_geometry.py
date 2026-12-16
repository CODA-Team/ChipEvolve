"""Validate a native position in block DBU and its conversion to microns."""

import math
import re
from typing import Any

from .client import EdaAiError
from .native_tickets import _digest, _name, evidence, execution


def pin_answer(ticket: dict[str, str], packet: dict[str, Any]) -> dict[str, Any]:
    result = execution(ticket, packet, pin=True)
    data = packet["data"]
    pin = data["pin"]
    source = data.get("object_facts_source")
    scale = pin.get("dbu_per_micron")
    if (
        not isinstance(source, dict)
        or source.get("snapshot") != packet["scope"]
        or not isinstance(source.get("database"), list)
        or len(source["database"]) != 1
        or not isinstance(source["database"][0], dict)
        or source["database"][0].get("category") != "raw_design_database"
        or not _digest(source["database"][0].get("sha256"))
        or not _name(pin.get("net"), 8192)
        or not isinstance(pin.get("parent_id"), str)
        or not re.fullmatch("inst:[1-9][0-9]*", pin["parent_id"])
        or pin.get("orientation")
        not in ("R0", "R90", "R180", "R270", "MX", "MY", "MXR90", "MYR90")
        or pin.get("position_basis") != "OpenDB dbITerm.getAvgXY"
        or type(scale) not in (int, float)
        or not math.isfinite(scale)
        or scale <= 0
    ):
        raise EdaAiError("missing original macro pin or database")
    if result["execution_status"] != "succeeded":
        return result
    ref = evidence(ticket, packet)
    if (
        data.get("position_success") is False
        and "position_um" not in data
        and "position_dbu" not in data
        and packet.get("status") == "partial"
        and packet.get("missing") == ["position_um"]
    ):
        return dict(
            result, status="unavailable", reason="getAvgXY returned false", **ref
        )
    dbu, um = data.get("position_dbu"), data.get("position_um")
    if (
        packet.get("status") != "available"
        or packet.get("missing") != []
        or data.get("position_success") is not True
        or not isinstance(dbu, list)
        or not isinstance(um, list)
        or len(dbu) != 2
        or len(um) != 2
        or any(type(v) is not int for v in dbu)
        or any(type(v) not in (float, int) or not math.isfinite(v) for v in um)
        or um != [v / scale for v in dbu]
    ):
        raise EdaAiError("invalid native pin position or conversion")
    return dict(
        result,
        status="available",
        answer=dict(
            x_um=um[0], y_um=um[1], orientation=pin["orientation"], net=pin["net"]
        ),
        database_sha256=source["database"][0]["sha256"],
        parent_id=pin["parent_id"],
        **ref,
    )
