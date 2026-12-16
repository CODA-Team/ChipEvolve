"""Narrow, transactional projections for immutable OpenDB snapshots.

No service reads write to the database. Old or incomplete snapshots use the
original records. The projections are reproducible entirely from those records.
"""

from __future__ import annotations

import json

SCHEMA = """
CREATE TABLE IF NOT EXISTS inspection_cells_v1 (
    snapshot_id TEXT NOT NULL,
    name TEXT NOT NULL,
    record_id TEXT NOT NULL,
    master TEXT NOT NULL,
    is_macro INTEGER,
    x1 INTEGER NOT NULL, y1 INTEGER NOT NULL,
    x2 INTEGER NOT NULL, y2 INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, name)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS inspection_catalog_v1 (
    snapshot_id TEXT PRIMARY KEY REFERENCES snapshots(snapshot_id),
    instances INTEGER,
    nets INTEGER,
    signals INTEGER,
    top_nets TEXT
);
"""

# A writer appending a new stage must never invalidate a previous stage. Also
# retire a projection if a repair tool touches an existing population.
for _table in ("records", "inspection_cells_v1"):
    for _event in ("INSERT", "UPDATE", "DELETE"):
        _keys = []
        if _event != "INSERT":
            _keys.append("OLD.snapshot_id")
        if _event != "DELETE":
            _keys.append("NEW.snapshot_id")
        SCHEMA += f"""
        CREATE TRIGGER IF NOT EXISTS invalidate_{_table}_v1_{_event}
        AFTER {_event} ON {_table}
        BEGIN
            DELETE FROM inspection_catalog_v1 WHERE snapshot_id IN ({",".join(_keys)});
        END;
        """

FANOUT = """SELECT record_id,replace(json_extract(payload,'$.name'),char(92),'') AS name,
             json_extract(payload,'$.attributes.fanout') AS score,
             CASE WHEN json_type(payload,'$.attributes.signal_type')='text'
               AND json_extract(payload,'$.attributes.signal_type')='SIGNAL'
               AND json_type(payload,'$.attributes.fanout')='integer'
               AND json_extract(payload,'$.attributes.fanout')>=0 THEN 1 ELSE 0 END AS valid
             FROM records WHERE snapshot_id=:sid AND record_type='entities'
             AND json_extract(payload,'$.kind')='net'
             AND (coalesce(json_type(payload,'$.attributes.signal_type'),'')!='text'
                  OR json_extract(payload,'$.attributes.signal_type') IN ('SIGNAL',''))
             ORDER BY valid ASC,score DESC,name ASC,record_id LIMIT :limit"""

SIGNALS = (
    "json_extract(payload,'$.kind')='net' AND "
    "json_extract(payload,'$.attributes.signal_type')='SIGNAL'"
)

CLASS = """CASE WHEN json_type(o.payload,'$.attributes.is_macro') IN ('integer','true','false')
          THEN json_extract(o.payload,'$.attributes.is_macro') END"""
COORDS = ("x_min", "y_min", "x_max", "y_max")
TYPED = " AND ".join(f"json_type(p.payload,'$.bbox.{k}')='integer'" for k in COORDS)

# Only complete, unambiguous populations qualify. Ignoring a bad/duplicate row
# here invalidates the whole projection in the count check below.
_CELLS = f"""INSERT OR IGNORE INTO main.inspection_cells_v1
    SELECT o.snapshot_id, json_extract(o.payload,'$.name'), o.record_id,
        json_extract(o.payload,'$.attributes.master'),
        {CLASS},
        json_extract(p.payload,'$.bbox.x_min'),json_extract(p.payload,'$.bbox.y_min'),
        json_extract(p.payload,'$.bbox.x_max'),json_extract(p.payload,'$.bbox.y_max')
    FROM main.records o CROSS JOIN main.records p
    WHERE o.snapshot_id=? AND o.record_type='entities'
        AND json_extract(o.payload,'$.kind')='instance'
        AND json_type(o.payload,'$.name')='text'
        AND json_type(o.payload,'$.attributes.master')='text'
        AND json_extract(o.payload,'$.attributes.master')!=''
        AND p.snapshot_id=o.snapshot_id AND p.record_type='physical_context'
        AND p.record_id=o.record_id AND {TYPED}"""


def boxes(ready):
    if ready:
        return """SELECT o.record_id, replace(o.name,char(92),'') AS name,
                o.master,o.is_macro,o.x1,o.y1,o.x2,o.y2,1 AS typed
                FROM main.inspection_cells_v1 o WHERE o.snapshot_id=:sid """
    return f"""SELECT o.record_id, replace(json_extract(o.payload,'$.name'),char(92),'') AS name,
                json_extract(o.payload,'$.attributes.master') AS master, {CLASS} AS is_macro,
                json_extract(p.payload,'$.bbox.x_min') AS x1,json_extract(p.payload,'$.bbox.y_min') AS y1,
                json_extract(p.payload,'$.bbox.x_max') AS x2,json_extract(p.payload,'$.bbox.y_max') AS y2,
                ({TYPED}) AS typed
                FROM records o LEFT JOIN records p ON p.snapshot_id=o.snapshot_id
                AND p.record_type='physical_context' AND p.record_id=o.record_id
                WHERE o.snapshot_id=:sid AND o.record_type='entities'
                AND json_extract(o.payload,'$.kind')='instance' """


def catalog(conn, sid):
    if not conn.execute(
        "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='inspection_catalog_v1'"
    ).fetchone():
        return None
    return conn.execute(
        "SELECT * FROM main.inspection_catalog_v1 WHERE snapshot_id=?", (sid,)
    ).fetchone()


def prepare(conn, snapshot):
    """Build in the caller's write transaction, publishing the marker last."""
    sid = snapshot["snapshot_id"]
    summary = snapshot.get("run_summary") or {}
    if catalog(conn, sid) is not None:
        return
    if not isinstance(summary, dict):
        return

    def complete(kind):
        value = summary.get(kind + "_count")
        if type(value) is not int or value <= 0:
            return None
        n = conn.execute(
            """SELECT COUNT(*) FROM main.records
            WHERE snapshot_id=? AND record_type='entities' AND json_extract(payload,'$.kind')=?""",
            (sid, kind),
        ).fetchone()[0]
        return n if n == value else None

    instances = complete("instance")
    nets = complete("net")
    if instances:
        clear = "DELETE FROM main.inspection_cells_v1 WHERE snapshot_id=?"
        conn.execute(clear, (sid,))
        conn.execute(_CELLS, (sid,))
        if conn.execute("SELECT changes()").fetchone()[0] != instances:
            conn.execute(clear, (sid,))
            instances = None
    signals = page = None
    if nets:
        signals = conn.execute(
            f"""SELECT COUNT(*) FROM main.records
            WHERE snapshot_id=? AND record_type='entities' AND {SIGNALS}""",
            (sid,),
        ).fetchone()[0]
        selected = [dict(row) for row in conn.execute(FANOUT, dict(sid=sid, limit=10))]
        if len(selected) != min(10, signals) or any(
            not row["valid"] for row in selected
        ):
            nets = signals = None
        else:
            page = json.dumps(selected, ensure_ascii=False, allow_nan=False)
    if instances or nets:
        conn.execute(
            "INSERT INTO main.inspection_catalog_v1 VALUES (?,?,?,?,?)",
            (sid, instances, nets, signals, page),
        )


def turnover(conn, left, right):
    """Both sides must have unique names, known masters and complete counts."""
    a, b = left["snapshot_id"], right["snapshot_id"]
    counts = []
    for snapshot, sid in ((left, a), (right, b)):
        meta = catalog(conn, sid)
        n = snapshot.get("run_summary", {}).get("instance_count")
        if type(n) is not int or not meta or meta["instances"] != n:
            return None
        counts.append(n)
    common, changed = conn.execute(
        """
        SELECT COUNT(*),coalesce(SUM(a.master!=b.master),0)
        FROM main.inspection_cells_v1 a JOIN main.inspection_cells_v1 b ON b.name=a.name
        WHERE a.snapshot_id=? AND b.snapshot_id=?""",
        (a, b),
    ).fetchone()
    return dict(
        from_count=counts[0],
        to_count=counts[1],
        common_count=common,
        added_count=counts[1] - common,
        removed_count=counts[0] - common,
        master_changed_count=changed,
    )
