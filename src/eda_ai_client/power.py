"""Explicit, resumable instance power calculations. Never submit via a read."""

from __future__ import annotations

import argparse
import hashlib
from http.client import HTTPException
import json
import os
import tempfile
import uuid
import math
import re
import sys
from pathlib import Path
from typing import Any

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError

_KEYS = ("internal", "switching", "leakage", "total")


def _name(text: str, size: int) -> bool:
    return (
        isinstance(text, str)
        and bool(text.strip())
        and len(text.encode()) <= size
        and not any(ord(c) < 32 for c in text)
    )


def _digest(text: str) -> bool:
    return isinstance(text, str) and bool(re.fullmatch(r"[0-9a-f]{64}", text))


def power_request(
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


def power_query(
    ticket: dict[str, str], wait_seconds: int
) -> tuple[str, dict[str, Any]]:
    if type(wait_seconds) is not int or not 0 <= wait_seconds <= 120:
        raise ValueError("wait_seconds must be an integer in 0..120")
    if not isinstance(ticket, dict) or not all(
        isinstance(v, str) for v in ticket.values()
    ):
        raise ValueError("invalid power ticket")
    copy = ticket.copy()
    sid = copy.pop("snapshot_id", "")
    run = copy.pop("run_id", "")
    digest = copy.pop("request_sha256", "")
    if (
        not _digest(digest)
        or not re.fullmatch("[A-Za-z0-9_-]{1,128}", run)
        or copy
        != power_request(
            sid, copy.get("name", ""), copy.get("request_id", ""), copy.get("scene")
        )
    ):
        raise ValueError("invalid power ticket")
    return sid, dict(copy, run_id=run, request_sha256=digest, wait_seconds=wait_seconds)


def _data(packet: dict[str, Any], sid: str) -> dict[str, Any]:
    if (
        not isinstance(packet, dict)
        or packet.get("contract_version") != "0.2"
        or packet.get("tool") != "instance_power"
        or not isinstance(packet.get("scope"), dict)
        or packet["scope"].get("snapshot_id") != sid
        or not isinstance(packet.get("data"), dict)
        or packet["data"].get("snapshot_id") != sid
    ):
        raise EdaAiError("power scope mismatch")
    return packet["data"]


def submitted(
    packet: dict[str, Any], sid: str, request: dict[str, str]
) -> dict[str, str]:
    ticket = _data(packet, sid).get("ticket")
    if (
        packet.get("status") != "available"
        or packet.get("missing") != []
        or not isinstance(ticket, dict)
        or {k: v for k, v in ticket.items() if k not in ("run_id", "request_sha256")}
        != dict(request, snapshot_id=sid)
    ):
        raise EdaAiError("unexpected power submission receipt")
    power_query(ticket, 0)
    return ticket


def power_answer(ticket: dict[str, str], packet: dict[str, Any]) -> dict[str, Any]:
    data = _data(packet, ticket["snapshot_id"])
    instance = data.get("instance")
    if (
        any(
            data.get(key) != ticket[key]
            for key in ("request_id", "request_sha256", "run_id")
        )
        or data.get("scene") != ticket.get("scene")
        or not isinstance(instance, dict)
        or instance.get("name") != ticket["name"]
        or not _name(instance.get("object_id"), 8192)
        or "scene" not in data
        or any(
            not _name(packet["scope"].get(k), 4096)
            for k in ("design_id", "revision_id", "run_id", "stage")
        )
        or data.get("snapshot") != packet["scope"]
    ):
        raise EdaAiError("power execution identity changed")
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
            or packet.get("missing") != ["power_w"]
            or "power_w" in data
        ):
            raise EdaAiError("unexpected incomplete power response")
        terminal = status in ("failed", "timed_out", "cancelled", "lost")
        return dict(
            result,
            status="failed" if terminal else "pending",
            reason=data.get("terminal_reason"),
        )
    values = data.get("power_w")
    refs = packet.get("evidence")
    if (
        packet.get("status") != "available"
        or packet.get("missing") != []
        or data.get("unit") != "W"
        or not isinstance(values, dict)
        or set(values) != set(_KEYS)
        or any(
            type(v) not in (float, int) or not math.isfinite(v) for v in values.values()
        )
        or not isinstance(refs, list)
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
        raise EdaAiError("missing verified power values or original report")
    return dict(
        result,
        status="available",
        answer={key + "_w": values[key] for key in _KEYS},
        artifact_id=refs[0]["artifact_id"],
        sha256=refs[0]["sha256"],
    )


def _saved_request(client: EdaAiClient, args: argparse.Namespace) -> dict[str, str]:
    """A lost POST reply leaves the same request on disk. A saved run only needs GET."""
    path = args.save
    if path is None or path.is_symlink():
        raise ValueError("provide a dedicated --save file for this calculation")
    existing = json.loads(path.read_bytes()) if path.exists() else {}
    if not isinstance(existing, dict):
        raise ValueError("invalid power file")
    key = (
        args.request_id
        if args.request_id is not None
        else existing.get("request_id", uuid.uuid4().hex)
    )
    request = power_request(args.snapshot, args.name, key, args.scene)
    if "run_id" in existing:
        sid, _ = power_query(existing, 0)
        if sid != args.snapshot or any(
            existing.get(k) != request.get(k) for k in ("name", "request_id", "scene")
        ):
            raise ValueError("saved power ticket is for a different request")
        return existing
    intent = dict(
        request,
        snapshot_id=args.snapshot,
        service_sha256=hashlib.sha256(client.data_url.encode()).hexdigest(),
    )
    if not existing:
        with path.open("x", encoding="utf-8") as out:
            json.dump(intent, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
    elif existing != intent:
        raise ValueError("saved power request or service differs")
    ticket = client.submit_instance_power(args.snapshot, **request)
    # Replace only our pre-submission record, never an unrelated existing file.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        pending = Path(tmp.name)
        try:
            tmp.write(json.dumps(ticket, ensure_ascii=False).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            if json.loads(path.read_bytes()) != intent or path.is_symlink():
                raise ValueError("power file changed during submission")
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
    return ticket


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Explicit native instance power analysis. Repeat the same command to recover."
    )
    parser.add_argument("--url", default=DEFAULT_DATA_URL)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--snapshot", help="submit a fresh calculation for this snapshot"
    )
    source.add_argument("--resume", type=Path, help="poll a ticket without submitting")
    parser.add_argument("--name", help="exact instance name")
    parser.add_argument(
        "--request-id", help="optional unique key (generated and saved by default)"
    )
    parser.add_argument("--scene")
    parser.add_argument(
        "--save", type=Path, help="one file per calculation, reused on retry"
    )
    parser.add_argument(
        "--answer-only",
        action="store_true",
        help="on success emit just the four numeric fields inside answer",
    )
    parser.add_argument("--wait-seconds", type=int, default=60)
    args = parser.parse_args(argv)
    try:
        if not 0 <= args.wait_seconds <= 120:
            raise ValueError("wait_seconds must be an integer in 0..120")
        client = EdaAiClient(data_url=args.url)
        if args.resume is not None:
            if any(
                option is not None
                for option in (args.name, args.request_id, args.scene, args.save)
            ):
                raise ValueError("resume does not accept submission options")
            ticket = json.loads(args.resume.read_bytes())
            if isinstance(ticket, dict) and "service_sha256" in ticket:
                raise ValueError(
                    "no run ticket yet, repeat the original --snapshot command"
                )
        else:
            ticket = _saved_request(client, args)
        answer = client.resume_instance_power(ticket, wait_seconds=args.wait_seconds)
        view = (
            {"answer": answer["answer"]}
            if args.answer_only and answer["status"] == "available"
            else answer
        )
        print(json.dumps(view, ensure_ascii=False, separators=(",", ":")))
        return {"available": 0, "pending": 2, "failed": 1}[answer["status"]]
    except (ValueError, EdaAiError, OSError, HTTPException) as exc:
        print(
            json.dumps(
                dict(
                    error=str(exc),
                    file=str(args.resume or args.save),
                    retry="repeat the same command after a transport failure",
                )
            ),
            file=sys.stderr,
        )
        return 1
