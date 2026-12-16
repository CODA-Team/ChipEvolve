"""Prepare a new immutable SQLite snapshot archive on explicit fast scratch space."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from .ingest import load_snapshot_directory
from .repository import DataStore


def _sha256(path):
    result = hashlib.sha256()
    with path.open("rb") as file:
        while block := file.read(4 * 1024 * 1024):
            result.update(block)
    return result.hexdigest()


def build_archive(sources, destination, scratch):
    """Use the normal importer privately. Publish a single closed file or nothing."""
    if not sources:
        raise ValueError("supply an exported snapshot directory")
    path = Path(destination).absolute()
    if os.path.lexists(path):
        raise FileExistsError(path)
    start = time.monotonic()
    counts = {}
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        private = Path(work) / "build.sqlite"
        with closing(DataStore(private)) as store:
            for folder in sources:
                snap = store.register(load_snapshot_directory(Path(folder)))
                counts[snap["snapshot"]["snapshot_id"]] = snap["record_counts"]
        if Path(str(private) + "-wal").exists():
            raise RuntimeError("snapshot archive is not checkpointed")
        built = time.monotonic()
        uri = private.absolute().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("invalid scratch database")
            rows = db.execute("SELECT snapshot_id,payload FROM snapshots")
            if {
                sid: json.loads(payload)["record_counts"] for sid, payload in rows
            } != counts:
                raise ValueError("registered snapshot manifest mismatch")
        checked = time.monotonic()
        # The destination is never a live writer's WAL target. A private file
        # on its own filesystem allows atomic installation without overwrites.
        with tempfile.TemporaryDirectory(dir=path.parent) as pending:
            copy = Path(pending) / "sealed.sqlite"
            digest = hashlib.sha256()
            with private.open("rb") as source, copy.open("xb") as target:
                while block := source.read(4 * 1024 * 1024):
                    target.write(block)
                    digest.update(block)
                os.fchmod(target.fileno(), 0o600)
                target.flush()
                os.fsync(target.fileno())
            # A second sequential pass checks the bytes actually published.
            # SQLite's page traversal stays on scratch even for slow targets.
            if _sha256(copy) != digest.hexdigest():
                raise ValueError("destination archive digest mismatch")
            if any(
                os.path.lexists(str(path) + ext) for ext in ("-wal", "-journal", "-shm")
            ):
                raise FileExistsError("destination has SQLite sidecars")
            os.link(copy, path)
            if hasattr(os, "O_DIRECTORY"):
                fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
    return dict(
        snapshots=counts,
        sha256=digest.hexdigest(),
        size_bytes=path.stat().st_size,
        build_seconds=built - start,
        check_seconds=checked - built,
        total_seconds=time.monotonic() - start,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("inputs", nargs="+", type=Path)
    args = parser.parse_args()
    print(json.dumps(build_archive(args.inputs, args.output, args.scratch)))


if __name__ == "__main__":
    main()
