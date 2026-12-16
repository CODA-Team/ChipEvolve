"""Selective summaries of one immutable OpenDB/OpenSTA stage."""

import math
import re
from collections import Counter

from . import inspection_index
from .inspections import _cite, _COORDS, _scale
from .metadata import TIME_TO_NS

SECTIONS = {"inventory", "core", "clocks", "max", "min"}


def _text(value):
    return isinstance(value, str) and value.strip()


def _ns(row, key):
    value = row.get(key)
    unit = row.get("time_unit") or row.get("unit")
    if (
        ("unit" in row and "time_unit" in row and row["unit"] != row["time_unit"])
        or type(value) not in (float, int)
        or not isinstance(unit, str)
        or unit not in TIME_TO_NS
    ):
        return None
    try:
        ns = value * TIME_TO_NS[unit]
    except OverflowError:
        return None
    return ns if math.isfinite(ns) else None


def _inventory(book, snap):
    _cite(book, snap, "population", ("instances", "nets", "macro_classification"))
    counts = book.inventory(snap)["indexed"]
    if not book.missing:
        counts["standard_cell_count"] = counts["instance_count"] - counts["macro_count"]
    return counts


def _core(book, snap):
    summary = snap.get("run_summary", {})
    box = summary.get("core_bbox")
    count = summary.get("instance_count")
    if (
        not isinstance(box, dict)
        or any(type(box.get(k)) is not int for k in _COORDS)
        or type(count) is not int
        or count < 0
    ):
        book.missing.append("core.native_geometry")
        return {}
    coords = [box[k] for k in _COORDS]
    a, b, c, d = coords
    if a >= c or b >= d:
        book.missing.append("core.extent")
        return {}
    scale = _scale(snap)
    sid = snap["snapshot_id"]
    conn = book.store.connection_for(sid)
    meta = inspection_index.catalog(conn, sid)
    boxes = inspection_index.boxes(bool(meta and meta["instances"] is not None))
    # Keep integer products in Python. SQLite may silently promote a product
    # to double precision before accumulating the areas.
    area = 0
    indexed = bool(meta and meta["instances"] is not None)
    # The projection is invalidated on any population change. Transfer
    # just macro and unknown rows, retaining the verified total.
    seen = meta["instances"] if indexed else 0
    where = " WHERE is_macro IS NOT 0" if indexed else ""
    for block, x1, y1, x2, y2, typed in conn.execute(
        f"WITH cells AS ({boxes}) SELECT is_macro,x1,y1,x2,y2,typed FROM cells{where}",
        {"sid": sid},
    ):
        if not indexed:
            seen += 1
        if block not in (0, 1) or (block and (not typed or x1 >= x2 or y1 >= y2)):
            book.missing.append("core.macro_geometry_or_classification")
            return {}
        if block:
            area += (x2 - x1) * (y2 - y1)
    if count != seen:
        book.missing.append("core.instance_count")
        return {}
    core = (c - a) * (d - b)
    _cite(
        book,
        snap,
        "core",
        ("instances", "location", "macro_classification"),
        dbu_per_micron=scale,
        core_bbox_dbu=coords,
        macro_area_dbu2=area,
        instances=seen,
        basis="sum of complete macro bbox areas, overlaps counted per macro",
    )
    return dict(
        core_bbox_um=[v / scale for v in coords],
        macro_area_um2=area / (scale * scale),
        macro_area_percent=100 * area / core,
    )


def _clocks(book, snap, context):
    path = context.get("constraints")
    clocks = context.get("clocks")
    refs = [
        r
        for r in snap.get("source_artifacts", [])
        if r.get("category") == "raw_constraints" and r.get("logical_path") == path
    ]
    if (
        not _text(path)
        or len(refs) != 1
        or not isinstance(clocks, list)
        or not clocks
        or len(clocks) > 256
    ):
        book.missing.append("clocks.declared_constraints_or_population")
        return {}
    ordered = {}
    for clock in clocks:
        if not isinstance(clock, dict):
            book.missing.append("clocks.record")
            return {}
        name = clock.get("name")
        flag = clock.get("virtual")
        period = _ns(clock, "period")
        if (
            not _text(name)
            or name in ordered
            or type(flag) not in (bool, int)
            or flag not in (0, 1)
            or period is None
            or period <= 0
        ):
            book.missing.append("clocks.name_period_or_virtual")
            return {}
        ordered[name] = dict(name=name, period_ns=period, virtual=bool(flag))
    book.cite(
        snap,
        "clocks",
        refs,
        basis="loaded constraint clock table, period converted by its declared unit",
        raw_clocks=clocks,
    )
    return dict(clocks=[ordered[k] for k in sorted(ordered)])


def _worst(book, snap, context, kinds):
    """Rank path headers by actual report type, including asynchronous groups."""
    summary = snap["run_summary"]
    count = summary.get("timing_path_count")
    if (
        type(count) is not int
        or count <= 0
        or context.get("requested_filters") != {}
        or context.get("parent_snapshot_id") is not None
    ):
        book.missing.append("worst.unfiltered_stored_sample")
        return {}
    paths = book.store.filtered(snap["snapshot_id"], "timing_paths")
    if len(paths) != count:
        book.missing.append("worst.incomplete_sample")
        return {}
    reports = {
        (r.get("artifact_id"), r.get("sha256"))
        for r in snap.get("source_artifacts", [])
        if r.get("category") == "raw_timing_report"
    }
    winners = {}
    counts = Counter()
    for p in paths:
        kind = p.get("path_type")
        if kind not in ("max", "min"):
            book.missing.append("worst.path_type")
            return {}
        if kind not in kinds:
            continue
        slack = _ns(p, "slack")
        start, end = p.get("startpoint"), p.get("endpoint")
        refs = p.get("evidence")
        if (
            not _text(start)
            or not _text(end)
            or slack is None
            or not isinstance(refs, list)
            or not refs
            or not all(
                isinstance(r, dict)
                and _text(r.get("artifact_id"))
                and isinstance(r.get("sha256"), str)
                and re.fullmatch("[a-f0-9]{64}", r["sha256"])
                and (r["artifact_id"], r["sha256"]) in reports
                for r in refs
            )
        ):
            book.missing.append("worst.unrankable_" + kind)
            return {}
        counts[kind] += 1
        rank = (slack, start, end)
        if kind not in winners or rank < winners[kind][0]:
            winners[kind] = (rank, p)
    output = {}
    for kind in sorted(kinds):
        if kind not in winners:
            book.missing.append("worst.no_" + kind)
            continue
        (slack, start, end), p = winners[kind]
        book.cite(
            snap,
            "worst." + kind,
            p["evidence"],
            path_id=p["path_id"],
            group=p.get("group"),
            path_type=kind,
            candidates=counts[kind],
            total=count,
            basis="stored checks only, all groups, ascending slack_ns then startpoint then endpoint",
        )
        output[kind] = dict(startpoint=start, endpoint=end, slack_ns=slack)
    return output


def read(book, snap):
    names = book.query["sections"].split(",")
    selected = set(names)
    if len(names) != len(selected) or selected - SECTIONS:
        raise ValueError(
            "select distinct sections from inventory, core, clocks, max, min"
        )
    result = {}
    if "inventory" in selected:
        result.update(_inventory(book, snap))
    if "core" in selected:
        result.update(_core(book, snap))
    if selected & {"clocks", "max", "min"}:
        ctx = snap.get("run_summary", {}).get("timing_context")
        if snap.get("coverage", {}).get("timing") != "parsed" or not isinstance(
            ctx, dict
        ):
            book.missing.append("stage.timing")
            return {}
        if "clocks" in selected:
            result.update(_clocks(book, snap, ctx))
        if kinds := selected & {"max", "min"}:
            result.update(_worst(book, snap, ctx, kinds))
    return {} if book.missing else result
