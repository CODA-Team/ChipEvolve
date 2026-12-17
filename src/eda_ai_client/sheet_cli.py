"""One run in, verified answers and a separate pending list out."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError
from .sheet import _load, read_sheet


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="chip-sheet",
        description="Read stored stage questions without submitting EDA jobs.",
    )
    parser.add_argument("--run", required=True)
    parser.add_argument("--url", default=DEFAULT_DATA_URL)
    parser.add_argument(
        "questions",
        nargs="*",
        help="complete questions, e.g. 'place clocks' 'global_route highest fanout'",
    )
    parser.add_argument(
        "--questions",
        dest="file",
        type=Path,
        help="question strings, or one or more complete tasks with an approved checklist",
    )
    parser.add_argument(
        "--certified",
        type=Path,
        help="approved report array or flow object containing reports, tasks or stage_sections",
    )
    parser.add_argument(
        "--save",
        type=Path,
        help="write full answers and evidence to a new file, print summary only",
    )
    parser.add_argument(
        "--reuse",
        type=Path,
        help="use verified reads from an earlier sheet for this run",
    )
    parser.add_argument("--receipt", help="trusted SHA-256 of --reuse file")
    parser.add_argument(
        "--offline", action="store_true", help="only read saved evidence"
    )
    args = parser.parse_args(argv)
    try:
        questions = args.questions or None
        if args.file:
            questions = _load(args.file.read_bytes())
            if args.questions or not isinstance(questions, (list, dict)):
                raise ValueError("choose one question file or separate strings")
        certified = None
        if args.certified:
            certified = _load(args.certified.read_bytes())
            if not isinstance(certified, (list, dict)):
                raise ValueError("expected a certified report array or flow object")
        report = read_sheet(
            EdaAiClient(data_url=args.url),
            args.run,
            questions,
            certified=certified,
            saved=args.reuse.read_bytes() if args.reuse else None,
            receipt=args.receipt,
            offline=args.offline,
        )
        output = dict(report["summary"])
        if args.save:
            raw = json.dumps(
                report, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode()
            with args.save.open("xb") as stream:
                stream.write(raw)
            output.update(
                record=str(args.save), receipt=hashlib.sha256(raw).hexdigest()
            )
        else:
            output["results"] = report["results"]
        print(
            json.dumps(
                output, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
        )
        return 0 if not output["pending"] else 2
    except (ValueError, EdaAiError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
