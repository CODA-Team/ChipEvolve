"""Transport checks shared by the two fixed native calculations."""

from __future__ import annotations

import re
from typing import Any

from .client import EdaAiError


def _name(text: str, size: int) -> bool:
    return (
        isinstance(text, str)
        and bool(text.strip())
        and len(text.encode()) <= size
        and not any(ord(c) < 32 for c in text)
    )


def _digest(text: str) -> bool:
    return isinstance(text, str) and bool(re.fullmatch(r"[0-9a-f]{64}", text))


def native_request(
    snapshot_id: str, name: str, request_id: str, scene: str | None
) -> dict[str, str]:
    if (
        not _name(snapshot_id, 1024)
        or not _name(name, 4096)
        or not isinstance(request_id, str)
        or not re.fullmatch("[A-Za-z0-9_-]{1,64}", request_id)
    ):
        raise ValueError("expected a snapshot, exact native name and stable request ID")
    request = dict(name=name, request_id=request_id)
    if scene is not None:
        if not _name(scene, 256):
            raise ValueError("invalid scene")
        request["scene"] = scene
    return request


def native_query(
    ticket: dict[str, str], wait_seconds: int, *, pin: bool = False
) -> tuple[str, dict[str, Any]]:
    if type(wait_seconds) is not int or not 0 <= wait_seconds <= 120:
        raise ValueError("wait_seconds must be an integer in 0..120")
    if not isinstance(ticket, dict) or not all(
        isinstance(v, str) for v in ticket.values()
    ):
        raise ValueError("invalid native ticket")
    copy = ticket.copy()
    sid = copy.pop("snapshot_id", "")
    run = copy.pop("run_id", "")
    digest = copy.pop("request_sha256", "")
    if pin:
        oid = copy.pop("object_id", "")
        if "scene" in copy or not re.fullmatch("iterm:[1-9][0-9]*", oid):
            raise ValueError("invalid pin ticket")
    if (
        not _digest(digest)
        or not re.fullmatch("[A-Za-z0-9_-]{1,128}", run)
        or copy
        != native_request(
            sid, copy.get("name", ""), copy.get("request_id", ""), copy.get("scene")
        )
    ):
        raise ValueError("invalid native ticket")
    if pin:
        copy["object_id"] = oid
    return sid, dict(copy, run_id=run, request_sha256=digest, wait_seconds=wait_seconds)


def _data(packet: dict[str, Any], sid: str, tool: str) -> dict[str, Any]:
    if (
        not isinstance(packet, dict)
        or packet.get("contract_version") != "0.2"
        or packet.get("tool") != tool
        or not isinstance(packet.get("scope"), dict)
        or packet["scope"].get("snapshot_id") != sid
        or not isinstance(packet.get("data"), dict)
        or packet["data"].get("snapshot_id") != sid
    ):
        raise EdaAiError("native scope mismatch")
    return packet["data"]


def submitted(
    packet: dict[str, Any], sid: str, request: dict[str, str], *, pin: bool = False
) -> dict[str, str]:
    ticket = _data(packet, sid, "pin_engineering" if pin else "instance_power").get(
        "ticket"
    )
    if (
        packet.get("status") != "available"
        or packet.get("missing") != []
        or not isinstance(ticket, dict)
        or {k: v for k, v in ticket.items() if k not in ("run_id", "request_sha256")}
        != dict(request, snapshot_id=sid)
    ):
        raise EdaAiError("unexpected native submission receipt")
    native_query(ticket, 0, pin=pin)
    return ticket


def execution(ticket, packet, *, pin=False):
    data = _data(
        packet, ticket["snapshot_id"], "pin_engineering" if pin else "instance_power"
    )
    obj = data.get("pin" if pin else "instance")
    if (
        any(
            data.get(k) != ticket[k] for k in ("request_id", "request_sha256", "run_id")
        )
        or not isinstance(obj, dict)
        or obj.get("name") != ticket["name"]
        or not _name(obj.get("object_id"), 8192)
        or (pin and obj["object_id"] != ticket["object_id"])
        or (not pin and ("scene" not in data or data["scene"] != ticket.get("scene")))
        or any(
            not _name(packet["scope"].get(k), 4096)
            for k in ("design_id", "revision_id", "run_id", "stage")
        )
        or data.get("snapshot") != packet["scope"]
    ):
        raise EdaAiError("native execution identity changed")
    missing = "position_um" if pin else "power_w"
    status = data.get("execution_status")
    result = dict(
        snapshot_id=ticket["snapshot_id"],
        name=ticket["name"],
        run_id=ticket["run_id"],
        execution_status=status,
    )
    if status != "succeeded":
        if (
            not isinstance(status, str)
            or not status
            or packet.get("status") != "partial"
            or packet.get("missing") != [missing]
            or missing in data
            or (pin and ("position_dbu" in data or "position_success" in data))
        ):
            raise EdaAiError("unexpected incomplete native response")
        terminal = status in ("failed", "timed_out", "cancelled", "lost")
        return dict(
            result,
            status="failed" if terminal else "pending",
            reason=data.get("terminal_reason"),
        )
    return result


def evidence(ticket, packet):
    refs = packet.get("evidence")
    if (
        not isinstance(refs, list)
        or len(refs) != 1
        or not isinstance(refs[0], dict)
        or refs[0].get("run_id") != ticket["run_id"]
        or refs[0].get("kind") != "analysis_report"
        or not _name(refs[0].get("artifact_id"), 1024)
        or not _digest(refs[0].get("sha256"))
        or type(refs[0].get("size_bytes")) is not int
        or refs[0]["size_bytes"] <= 0
        or not isinstance(refs[0].get("metadata"), dict)
        or refs[0]["metadata"].get("report") != "native"
    ):
        raise EdaAiError("missing original native report")
    return dict(artifact_id=refs[0]["artifact_id"], sha256=refs[0]["sha256"])
