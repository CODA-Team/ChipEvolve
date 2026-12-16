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
import sys
from pathlib import Path
from typing import Any

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError
from .native_tickets import evidence, execution, native_request, native_query

_KEYS = ("internal", "switching", "leakage", "total")


def power_answer(ticket: dict[str, str], packet: dict[str, Any]) -> dict[str, Any]:
    result = execution(ticket, packet)
    if result["execution_status"] != "succeeded":
        return result
    data = packet["data"]
    values = data.get("power_w")
    if (
        packet.get("status") != "available"
        or packet.get("missing") != []
        or data.get("unit") != "W"
        or not isinstance(values, dict)
        or set(values) != set(_KEYS)
        or any(
            type(v) not in (float, int) or not math.isfinite(v) for v in values.values()
        )
    ):
        raise EdaAiError("missing verified power values")
    return dict(
        result,
        status="available",
        answer={key + "_w": values[key] for key in _KEYS},
        **evidence(ticket, packet),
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
    request = native_request(args.snapshot, args.name, key, args.scene)
    if "run_id" in existing:
        sid, _ = native_query(existing, 0)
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
