"""Prepare projections in an existing writable store during an offline maintenance window."""

import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .inspection_index import catalog, prepare
from .repository import DataStore


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--snapshot", action="append", required=True)
    args = p.parse_args()
    if not args.db.is_file():
        p.error("an existing Data Foundation store is required")
    # A writable DataStore would install tables and switch journaling modes.
    # Check the complete request first without changing an unrelated SQLite file.
    try:
        with closing(
            sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
        ) as reader:
            reader.execute(
                "SELECT snapshot_id,record_type,record_id,ordinal,payload FROM records LIMIT 0"
            )
            for sid in set(args.snapshot):
                row = reader.execute(
                    "SELECT payload FROM snapshots WHERE snapshot_id=?", (sid,)
                ).fetchone()
                if not row or json.loads(row[0]).get("snapshot_id") != sid:
                    p.error("expected an existing local snapshot")
    except (sqlite3.Error, ValueError, TypeError, AttributeError) as exc:
        p.error(f"expected an existing Data Foundation store ({exc})")
    with closing(DataStore(args.db)) as store:
        c = store.connection
        for sid in dict.fromkeys(args.snapshot):
            start = time.monotonic()
            with c:
                c.execute("BEGIN IMMEDIATE")
                snapshot = store.snapshot(sid)
                existing = catalog(c, sid) is not None
                prepare(c, snapshot)
                row = catalog(c, sid)
            print(
                json.dumps(
                    dict(
                        snapshot_id=sid,
                        existing=existing,
                        indexed={
                            key: row[key] for key in ("instances", "nets", "signals")
                        }
                        if row
                        else None,
                        seconds=time.monotonic() - start,
                    )
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
