"""Single-command timing review with full evidence saved outside the prompt."""

import argparse
import json
import sys
from http.client import HTTPException
from pathlib import Path

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError
from .timing import replay_timing, review_timing
from .timing_review import COUNT_FIELDS, timing_brief, timing_counts


def main(argv=None):
    cli = argparse.ArgumentParser(
        prog="chip-timing",
        description="Compare negative target samples. Read only unless explicitly completing missing baselines.",
    )
    cli.add_argument("--url", default=DEFAULT_DATA_URL)
    cli.add_argument("--run")
    cli.add_argument("--from", dest="before")
    cli.add_argument("--to", dest="after")
    cli.add_argument("--check", choices=("setup", "hold", "both"))
    cli.add_argument(
        "--save", type=Path, required=True, help="one evidence file per comparison"
    )
    cli.add_argument(
        "--complete-missing",
        action="store_true",
        help="allow one batch of original-input STA queries",
    )
    cli.add_argument("--wait", type=int, help="seconds to wait for the batch (0..120)")
    cli.add_argument(
        "--resume",
        action="store_true",
        help="recover the same comparison, poll a saved execution",
    )
    cli.add_argument(
        "--replay",
        metavar="SHA256",
        help="verify --save offline against its trusted receipt",
    )
    view = cli.add_mutually_exclusive_group()
    view.add_argument(
        "--brief",
        action="store_true",
        help="print a short Chinese summary instead of JSON",
    )
    view.add_argument(
        "--rows", action="store_true", help="also print the full negative worksheet"
    )
    view.add_argument(
        "--columns",
        nargs="+",
        choices=COUNT_FIELDS,
        help="integer rows in setup then hold order",
    )
    args = cli.parse_args(argv)
    if args.columns and len(args.columns) != len(set(args.columns)):
        cli.error("select distinct columns")
    try:
        if args.replay is not None:
            if (
                args.resume
                or args.complete_missing
                or any(
                    x is not None
                    for x in (args.run, args.before, args.after, args.check, args.wait)
                )
            ):
                cli.error(
                    "replay uses only --save, --replay and an optional output view"
                )
            answer = replay_timing(args.save.read_bytes(), args.replay)
        else:
            if not all([args.run, args.before, args.after]):
                cli.error("provide --run, --from and --to")
            answer = review_timing(
                EdaAiClient(data_url=args.url),
                args.run,
                args.before,
                args.after,
                args.save,
                check=args.check or "both",
                complete_missing=args.complete_missing,
                resume=args.resume,
                wait_seconds=120 if args.wait is None else args.wait,
            )
        out = dict(answer["summary"], record=str(args.save), receipt=answer["receipt"])
        if args.rows:
            out["rows"] = answer["rows"]
        if args.columns:
            for counts in timing_counts(out, args.columns):
                print(*counts)
        elif args.brief:
            print(timing_brief(out))
        else:
            print(
                json.dumps(
                    out, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                )
            )
        if out["execution"] in ("prepared", "pending", "failed") or any(
            r["unresolved"] for r in out["checks"].values()
        ):
            return 3
        return 0
    except (
        OSError,
        EdaAiError,
        HTTPException,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        OverflowError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 2
