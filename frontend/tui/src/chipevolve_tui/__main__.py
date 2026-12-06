"""Command-line entry point for the ChipEvolve terminal interface."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from urllib.parse import urlsplit

from .actions import LocalActionRunner
from .app import ChipEvolveApp
from .client import BffClient
from .embedded_bff import EmbeddedBff


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    connection = parser.add_mutually_exclusive_group(required=True)
    connection.add_argument(
        "--config", type=Path, help="Start a loopback BFF with this deployment JSON"
    )
    connection.add_argument("--bff-url", help="Base URL of an existing frontend BFF")
    parser.add_argument("--token", help="Bearer token for --bff-url")
    parser.add_argument("--poll-seconds", type=float, default=5.0)
    parser.add_argument("--design", help="Initial design ID filter")
    args = parser.parse_args(argv)
    if args.token is not None and args.config is not None:
        parser.error("--token requires --bff-url")
    if not math.isfinite(args.poll_seconds) or args.poll_seconds <= 0:
        parser.error("--poll-seconds must be finite and positive")
    if args.bff_url:
        try:
            url = urlsplit(args.bff_url)
            valid_url = (
                url.scheme in {"http", "https"}
                and url.hostname
                and not (url.query or url.fragment)
            )
            _ = url.port
        except ValueError:
            valid_url = False
        if not valid_url:
            parser.error("--bff-url requires an HTTP(S) base URL")
    return args


def _run(args: argparse.Namespace, base_url: str, token: str | None) -> None:
    ChipEvolveApp(
        BffClient(base_url, token=token),
        poll_seconds=args.poll_seconds,
        design=args.design,
        action_runner=LocalActionRunner(args.config),
    ).run()


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.config is None:
        _run(args, args.bff_url, args.token)
    else:
        try:
            with EmbeddedBff(args.config) as server:
                _run(args, server.base_url, server.token)
        except (OSError, ValueError, KeyError, ImportError) as error:
            raise SystemExit(f"Embedded BFF: {error}") from error


if __name__ == "__main__":
    main()
