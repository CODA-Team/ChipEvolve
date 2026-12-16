"""Stdlib command-line client, also suitable for a JSON-in JSON-out tool host."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError
from .facts import FactSession


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chip-facts")
    parser.add_argument("--url", default=DEFAULT_DATA_URL)
    parser.add_argument(
        "--bind", action="append", required=True, metavar="ALIAS=SNAPSHOT_ID"
    )
    parser.add_argument(
        "--save", type=Path, help="write full verified JSON proof to a new file"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--schema", action="store_true")
    group.add_argument("--call", help="JSON object or - for stdin")
    group.add_argument(
        "--replay", type=Path, help="offline proof JSON, requires --receipt"
    )
    parser.add_argument("--receipt", help="trusted SHA-256 of the saved fact packet")
    args = parser.parse_args(argv)
    try:
        bindings = dict(b.split("=", 1) for b in args.bind)
        if len(bindings) != len(args.bind):
            raise ValueError("duplicate snapshot alias")
        session = FactSession(EdaAiClient(data_url=args.url), bindings)
        if bool(args.replay) != bool(args.receipt):
            raise ValueError("--replay and --receipt must be used together")
        if args.schema:
            print(json.dumps(session.tool(), ensure_ascii=False))
            return 0
        if args.replay:
            packet = json.loads(args.replay.read_text(encoding="utf-8"))
            result = session.replay(packet, receipt=args.receipt)
        else:
            request = json.loads(sys.stdin.read() if args.call == "-" else args.call)
            if not isinstance(request, dict):
                raise ValueError("expected a JSON object")
            result = session.call(request)
        if args.save:
            with args.save.open("x", encoding="utf-8") as file:
                json.dump(session.proof(result["receipt"]), file, ensure_ascii=False)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0 if result["status"] == "available" else 2
    except (ValueError, EdaAiError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
