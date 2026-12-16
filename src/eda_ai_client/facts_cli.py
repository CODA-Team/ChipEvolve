"""Stdlib command-line client, also suitable for a JSON-in JSON-out tool host."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError
from .facts import FactSession
from .grid import grid_text
from .inspections import FLOW_STAGES, StageSession, compile_inspection
from .scan import scan_runs
from .screen import compile_screen, screen_results, screen_text
from .stored_path import StoredPath


def _screen(client, args):
    if (
        not args.result
        or not args.candidate
        or any(
            x is not None
            for x in (
                args.run,
                args.current,
                args.baseline,
                args.kind,
                args.fields,
                args.answer_schema,
            )
        )
        or args.answer_only
        or args.exceptions_only
    ):
        raise ValueError("screen needs --result and one or more --candidate results")
    if bool(args.saved_comparisons) != (args.receipt is not None):
        raise ValueError("--saved-comparisons requires its trusted --receipt")
    saved = None
    if args.saved_comparisons:
        raw = args.saved_comparisons.read_bytes()
        if hashlib.sha256(raw).hexdigest() != args.receipt:
            raise ValueError("saved comparison receipt mismatch")
        saved = json.loads(raw)
        if not isinstance(saved, dict):
            raise ValueError("expected a comparison archive")
    packets = {}
    result = screen_results(
        client,
        json.loads(args.result.read_bytes()),
        [json.loads(p.read_bytes()) for p in args.candidate],
        minimum=args.min,
        maximum=args.max,
        tradeoffs=args.tradeoffs,
        loss_ps=args.loss_ps,
        where=args.where or "",
        proofs=saved,
        on_proof=packets.__setitem__ if args.save else None,
    )
    if args.save:
        raw = json.dumps(
            packets, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
        with args.save.open("xb") as stream:
            stream.write(raw)
        result["receipt"] = hashlib.sha256(raw).hexdigest()
    if args.text:
        print(screen_text(result))
        if args.save:
            print("SHA-256", result["receipt"])
    else:
        print(
            json.dumps(
                result, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
        )
    return 0 if result["status"] == "available" else 2


def _grid_text_read(args):
    """Reject unrelated modes before sending any request or writing a file."""
    if (
        args.answer_only
        or args.answer_schema
        or args.fields is not None
        or args.baseline is not None
        or (args.replay and args.current is not None)
        or args.result
        or args.bind
        or args.exceptions_only
        or len(args.run or []) > 1
    ):
        raise ValueError("--text needs one complete grid question or saved grid proof")
    if args.replay:
        return
    stages = {v.split("=", 1)[0] for v in args.stage or FLOW_STAGES}
    if args.current and not args.stage:
        stages.add(args.current)
    plan = compile_inspection(
        args.ask or "",
        {k: k for k in stages},
        current=args.current,
        baseline=args.baseline,
    )
    if not plan or plan["task"] not in ("grid_rank", "hotspots"):
        raise ValueError(
            "--text needs a grid question, e.g. 'global_route M2-M9 routing hotspots'"
        )


def _scan(client, args):
    if (
        args.ask is None
        or any(
            x is not None
            for x in (
                args.bind,
                args.result,
                args.current,
                args.baseline,
                args.fields,
                args.answer_schema,
            )
        )
        or args.answer_only
    ):
        raise ValueError(
            "for repeated runs use --ask, optional --stage, --exceptions-only and --save"
        )
    packets = {}
    report = scan_runs(
        client,
        args.run,
        args.ask,
        stages=args.stage,
        exceptions_only=args.exceptions_only,
        on_proof=packets.__setitem__ if args.save else None,
    )
    if args.save:
        with args.save.open("x", encoding="utf-8") as file:
            json.dump(packets, file, ensure_ascii=False)
    print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    return 0 if report["status"] == "available" else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chip-facts")
    parser.add_argument("--url", default=DEFAULT_DATA_URL)
    parser.add_argument(
        "--run",
        action="append",
        help="pin a run, repeat for the same stage report or numeric check on several runs",
    )
    parser.add_argument(
        "--exceptions-only",
        action="store_true",
        help="for --run checks show only unmatched and unavailable runs",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--bind", action="append", metavar="ALIAS=SNAPSHOT_ID")
    source.add_argument("--stage", action="append", metavar="STAGE[=SNAPSHOT_ID]")
    source.add_argument("--result", type=Path, help="experiment result.json")
    parser.add_argument("--current", help="bound stage for unqualified measurements")
    parser.add_argument("--baseline", help="bound reference for changes at --current")
    parser.add_argument(
        "--candidate",
        type=Path,
        action="append",
        help="comparison result, repeat with --min, --max or a complete screen question",
    )
    parser.add_argument(
        "--save", type=Path, help="write full verified JSON proof to a new file"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    parser.add_argument(
        "--loss-ps", help="comma-separated maximum slack losses in ps for --tradeoffs"
    )
    group.add_argument(
        "--tradeoffs",
        action="store_true",
        help="compare all six final metrics and slack budgets without choosing weights",
    )
    group.add_argument(
        "--min",
        metavar="METRIC",
        help="minimum final PPA metric across candidates, including ties",
    )
    group.add_argument(
        "--max",
        metavar="METRIC",
        help="maximum final PPA metric across candidates, including ties",
    )
    parser.add_argument(
        "--where", help="screen filters such as WS>=base,AREA<=base (ns, W, um^2)"
    )
    parser.add_argument(
        "--saved-comparisons",
        type=Path,
        help="reuse trusted --save packets offline with --receipt",
    )
    parser.add_argument(
        "--text",
        action="store_true",
        help="Chinese screen result or grid read, e.g. --ask 'global_route M2-M9 routing hotspots'",
    )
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
    group.add_argument(
        "--brief",
        metavar="STAGE",
        help="one design report, optionally select --fields or --answer-schema",
    )
    group.add_argument(
        "--report",
        metavar="TEXT",
        help="host-certified canonical report with --stage and --answer-schema",
    )
    parser.add_argument(
        "--path-check",
        choices=("setup", "hold"),
        help="certified exact path --report only, supply stages in observation order",
    )
    group.add_argument("--call", help="JSON object or - for stdin")
    group.add_argument(
        "--replay", type=Path, help="offline proof JSON, requires --receipt"
    )
    parser.add_argument("--receipt", help="trusted SHA-256 of the saved fact packet")
    view = parser.add_mutually_exclusive_group()
    view.add_argument(
        "--fields", help="stage or connectivity fields, e.g. clocks,max,min"
    )
    view.add_argument(
        "--answer-schema",
        type=Path,
        help="typed inner answer object for --brief, --report, stage --ask or --replay",
    )
    parser.add_argument(
        "--answer-only",
        action="store_true",
        help="return just the answer wrapper on success",
    )
    args = parser.parse_args(argv)
    try:
        if args.path_check and (
            args.report is None or args.baseline or args.fields is not None
        ):
            raise ValueError(
                "--path-check requires a certified --report without --baseline or --fields"
            )
        if args.loss_ps is not None and not args.tradeoffs:
            raise ValueError("--loss-ps requires --tradeoffs")
        client = EdaAiClient(data_url=args.url)
        if args.ask is not None and args.result and args.candidate:
            plan = compile_screen(args.ask)
            if plan:
                if args.where is not None:
                    raise ValueError("include the entire condition in the question")
                args.min, args.max, args.where = (
                    plan.get("minimum"),
                    plan.get("maximum"),
                    plan["where"],
                )
        if args.tradeoffs or args.min is not None or args.max is not None:
            return _screen(client, args)
        if args.text:
            _grid_text_read(args)
        if (
            args.where is not None
            or args.saved_comparisons
            or len(args.candidate or []) > 1
        ):
            raise ValueError(
                "screen options and repeated candidates require --min, --max or a supported screen question"
            )
        if (
            (args.current is not None or args.baseline is not None)
            and not args.stage
            and not (args.run and len(args.run) == 1 and args.ask is not None)
        ):
            raise ValueError(
                "--current and --baseline require --stage or one --run with --ask"
            )
        if bool(args.replay) != bool(args.receipt):
            raise ValueError("--replay and --receipt must be used together")
        if args.candidate and not args.result:
            raise ValueError("--candidate requires --result")
        if args.kind is not None and args.mentions is None:
            raise ValueError("--kind requires --mentions")
        if args.exceptions_only and not args.run:
            raise ValueError("--exceptions-only needs --run")
        if args.run and (len(args.run) > 1 or args.exceptions_only):
            return _scan(client, args)
        if args.report is not None and (not args.answer_schema or not args.stage):
            raise ValueError("--report requires --stage and --answer-schema")
        if args.brief is not None and (
            args.bind or args.result or not (args.stage or args.run is not None)
        ):
            raise ValueError("--brief requires --stage or --run")
        schema = None
        if args.answer_schema or args.fields is not None:
            if not (
                (
                    args.ask is not None
                    or args.replay
                    or args.brief is not None
                    or args.report is not None
                )
                and (args.stage or args.run is not None)
            ):
                raise ValueError(
                    "select fields on a stage question or saved stage report"
                )
            if args.answer_schema:
                schema = json.loads(args.answer_schema.read_text(encoding="utf-8"))
                if not isinstance(schema, dict):
                    raise ValueError("expected inner answer schema object")
        if args.run is not None:
            if (
                args.bind
                or args.result
                or args.schema
                or args.question_schema
                or args.replay
            ):
                raise ValueError("--run requires an online stage read")
            stages = args.stage or ([args.brief] if args.brief is not None else None)
            if not stages:
                session = StageSession.for_question(
                    client,
                    args.run[0],
                    args.ask,
                    current=args.current,
                    baseline=args.baseline,
                )
            else:
                session = StageSession.from_run(
                    client,
                    args.run[0],
                    stages,
                    current=args.current,
                    baseline=args.baseline,
                )
        elif args.result:
            candidate = None
            if args.candidate:
                candidate = json.loads(args.candidate[0].read_text(encoding="utf-8"))
                if not isinstance(candidate, dict):
                    raise ValueError("expected candidate result object")
            session = FactSession.from_results(
                client, json.loads(args.result.read_text(encoding="utf-8")), candidate
            )
        else:
            if not (args.stage or args.bind):
                raise ValueError("supply --run, --stage, --bind or --result")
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
        if args.schema or args.question_schema:
            tool = session.question_tool() if args.question_schema else session.tool()
            print(json.dumps(tool, ensure_ascii=False))
            return 0
        if args.mentions is not None:
            if not isinstance(session, StageSession) or not args.current or args.save:
                raise ValueError(
                    "--mentions needs --stage and --current, without --save"
                )
            result = session.mentions(args.mentions, kind=args.kind or "instance")
        elif args.brief is not None:
            result = session.brief(args.brief, fields=args.fields, schema=schema)
        elif args.report is not None:
            if args.path_check:
                result = session.report(
                    args.report,
                    schema,
                    path_check=args.path_check,
                    stage_order=list(session.stages),
                )
            else:
                result = session.report(args.report, schema)
        elif args.ask is not None:
            result = (
                session.ask(args.ask, schema=schema)
                if schema is not None
                else session.ask(args.ask)
            )
        elif args.replay:
            packet = json.loads(args.replay.read_text(encoding="utf-8"))
            result = session.replay(packet, receipt=args.receipt)
        else:
            request = json.loads(sys.stdin.read() if args.call == "-" else args.call)
            if not isinstance(request, dict):
                raise ValueError("expected a JSON object")
            result = session.call(request)
        if (
            args.brief is None
            and (args.fields is not None or (args.replay and schema is not None))
            and result["status"] == "available"
        ):
            if result["task"] == "stage_facts":
                result = session.select_brief(
                    result["receipt"], fields=args.fields, schema=schema
                )
            elif result["task"] == "path_trace":
                packet = session.proof(result["receipt"])
                result = StoredPath(packet, receipt=result["receipt"]).select(
                    fields=args.fields, schema=schema
                )
            else:
                result = session.select_links(
                    result["receipt"], fields=args.fields, schema=schema
                )
        if args.text and result.get("task") not in ("grid_rank", "hotspots"):
            raise ValueError("--text requires a grid response or a saved grid proof")
        if args.save and ("receipt" in result or "source_receipt" in result):
            saved_receipt = result.get("receipt") or result["source_receipt"]
            with args.save.open("x", encoding="utf-8") as file:
                json.dump(session.proof(saved_receipt), file, ensure_ascii=False)
        if args.text:
            print(grid_text(result, session.proof(result["receipt"])))
            if args.save:
                print("SHA-256", result["receipt"])
            return 0 if result["status"] == "available" else 2
        output = (
            {"answer": result["answer"]}
            if args.answer_only and result["status"] == "available"
            else result
        )
        print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
        return 0 if result["status"] == "available" else 2
    except (ValueError, EdaAiError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
