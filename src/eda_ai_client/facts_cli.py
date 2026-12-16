"""Stdlib command-line client, also suitable for a JSON-in JSON-out tool host."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError
from .facts import FactSession
from .inspections import StageSession


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chip-facts")
    parser.add_argument("--url", default=DEFAULT_DATA_URL)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--bind", action="append", metavar="ALIAS=SNAPSHOT_ID")
    source.add_argument("--stage", action="append", metavar="STAGE=SNAPSHOT_ID")
    source.add_argument("--result", type=Path, help="experiment result.json")
    parser.add_argument("--current", help="bound stage for unqualified measurements")
    parser.add_argument("--baseline", help="bound reference for changes at --current")
    parser.add_argument("--candidate", type=Path, help="second result for comparisons")
    parser.add_argument(
        "--save", type=Path, help="write full verified JSON proof to a new file"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--schema", action="store_true")
    group.add_argument(
        "--question-schema",
        action="store_true",
        help="minimal tool for forwarding the complete question to --ask",
    )

    group.add_argument(
        "--ask", help="stored facts, e.g. 'WNS是多少？' or 'worst hold path'"
    )
    group.add_argument(
        "--mentions",
        help="locate verbatim names in text at --current without planning or executing",
    )
    parser.add_argument(
        "--kind",
        choices=("instance", "net", "pin"),
        help="object kind for --mentions, default instance",
    )
    group.add_argument("--call", help="JSON object or - for stdin")
    group.add_argument(
        "--replay", type=Path, help="offline proof JSON, requires --receipt"
    )
    parser.add_argument("--receipt", help="trusted SHA-256 of the saved fact packet")
    args = parser.parse_args(argv)
    try:
        client = EdaAiClient(data_url=args.url)
        if (args.current is not None or args.baseline is not None) and not args.stage:
            raise ValueError("--current and --baseline require --stage")
        if args.result:
            candidate = None
            if args.candidate:
                candidate = json.loads(args.candidate.read_text(encoding="utf-8"))
                if not isinstance(candidate, dict):
                    raise ValueError("expected candidate result object")
            session = FactSession.from_results(
                client, json.loads(args.result.read_text(encoding="utf-8")), candidate
            )
        else:
            if args.candidate:
                raise ValueError("--candidate requires --result")
            bindings = dict(b.split("=", 1) for b in (args.stage or args.bind))
            if len(bindings) != len(args.stage or args.bind):
                raise ValueError("duplicate snapshot alias")
            session = (
                StageSession(
                    client, bindings, current=args.current, baseline=args.baseline
                )
                if args.stage
                else FactSession(client, bindings)
            )
        if bool(args.replay) != bool(args.receipt):
            raise ValueError("--replay and --receipt must be used together")
        if args.schema or args.question_schema:
            tool = session.question_tool() if args.question_schema else session.tool()
            print(json.dumps(tool, ensure_ascii=False))
            return 0
        if args.kind is not None and args.mentions is None:
            raise ValueError("--kind requires --mentions")
        if args.mentions is not None:
            if not isinstance(session, StageSession) or not args.current or args.save:
                raise ValueError(
                    "--mentions needs --stage and --current, without --save"
                )
            result = session.mentions(args.mentions, kind=args.kind or "instance")
        elif args.ask is not None:
            result = session.ask(args.ask)
        elif args.replay:
            packet = json.loads(args.replay.read_text(encoding="utf-8"))
            result = session.replay(packet, receipt=args.receipt)
        else:
            request = json.loads(sys.stdin.read() if args.call == "-" else args.call)
            if not isinstance(request, dict):
                raise ValueError("expected a JSON object")
            result = session.call(request)
        if args.save and "receipt" in result:
            with args.save.open("x", encoding="utf-8") as file:
                json.dump(session.proof(result["receipt"]), file, ensure_ascii=False)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0 if result["status"] == "available" else 2
    except (ValueError, EdaAiError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
