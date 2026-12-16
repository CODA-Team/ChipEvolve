"""Exact source-path observations across explicitly bound stages and supplements."""

import math

from .inspections import _footprint, _inputs

_SECTIONS = {"timing", "pins", "increments", "peaks", "footprint"}
_IDENTITY = ("design_id", "revision_id", "run_id")


def _context(snap):
    return snap.get("run_summary", {}).get("timing_context") or {}


def _row(book, base, extra, sections):
    q = book.query
    ctx = _context(base)
    if (
        ctx.get("requested_filters")
        or ctx.get("parent_snapshot_id")
        or not ctx.get("libraries")
        or not ctx.get("constraints")
        or not ctx.get("executor")
        or type(ctx.get("ideal_clocks")) is not bool
    ):
        book.missing.append("original_context")
        return {}
    inputs = _inputs(book, base, "original")
    snap = base
    if extra:
        snap = book.store.snapshot(extra)
        query = _context(snap)
        if (
            query.get("parent_snapshot_id") != base["snapshot_id"]
            or query.get("requested_filters")
            != {"from_pin": q["startpoint"], "to_pin": q["endpoint"]}
            or any(snap.get(k) != base[k] for k in (*_IDENTITY, "stage"))
            or _inputs(book, snap, "analysis") != inputs
        ):
            book.missing.append("supplement_identity")
            return {}
    if book.missing or snap.get("coverage", {}).get("timing") != "parsed":
        book.missing.append("timing_evidence")
        return {}
    # A new timing run cannot reconstruct missing physical evidence.
    if "footprint" in sections and any(
        base.get("coverage", {}).get(k) != "parsed"
        for k in (
            "pins",
            "nets",
            "driver_loads",
            "instances",
            "location",
            "macro_classification",
        )
    ):
        book.missing.append("connectivity")
        return {}
    match = book.ranked(snap, q["check"])
    if not match["matching"]:
        # Never retry a successful directed analysis with an empty result.
        book.missing[:] = ["no_directed_match" if extra else "no_stored_match"]
        return {}
    if match["matching"] != 1 or book.missing:
        book.missing.append("unique_complete_path")
        return {}
    p = match["paths"][0]
    points = book.selected_points[p["path_id"]]
    if (
        not p.get("group")
        or not p.get("corner")
        or (ctx.get("corner") and p["corner"] != ctx["corner"])
        or any(
            type(p.get(k)) not in (int, float) or not math.isfinite(p[k])
            for k in ("slack_ns", "arrival_ns", "required_ns")
        )
        or (p["startpoint"], p["endpoint"]) != (q["startpoint"], q["endpoint"])
        or (points[0]["pin_name"], points[-1]["pin_name"])
        != (p["startpoint"], p["endpoint"])
    ):
        book.missing.append("path_identity")
        return {}
    result = dict(
        stage=base["stage"],
        source="directed" if extra else "stored",
        group=p["group"],
        corner=p["corner"],
        ideal_clocks=ctx["ideal_clocks"],
        parasitic_mode=ctx.get("parasitic_mode"),
        slack_ns=p["slack_ns"],
        arrival_ns=p["arrival_ns"],
        required_ns=p["required_ns"],
    )
    if "pins" in sections:
        result["data_pin_names"] = [point["pin_name"] for point in points]
    if "increments" in sections:
        if any(not isinstance(point.get("instance_name"), str) for point in points):
            book.missing.append("instance_name")
            return {}
        result.update(
            cell_increment_ns=p["cell_increment_ns"],
            wire_increment_ns=p["wire_increment_ns"],
            largest_increment_ns=p["largest"]["increment_ns"],
            from_pin=p["largest"]["from_pin"],
            to_pin=p["largest"]["to_pin"],
        )
    if "peaks" in sections:
        peaks = book.peaks(points, "peaks")
        if book.missing:
            return {}
        result.update(
            max_slew_pin=peaks["slew"]["pin"],
            max_slew_ns=peaks["slew"]["max_value_ns"],
            max_capacitance_pin=peaks["load"]["pin"],
            max_capacitance_ff=peaks["load"]["max_value_ff"],
        )
    if "footprint" in sections:
        book.database_identity(snap, base)
        result.update(_footprint(book, snap, base, points))
    return result


def trace(book, main):
    q = book.query
    sections = q.get("sections", "timing").split(",")
    if (
        set(sections) - _SECTIONS
        or len(sections) != len(set(sections))
        or "via" in q
        and "to" not in q
        or any(k + "_timing" in q and k not in q for k in ("via", "to"))
        or any(
            len(q[k]) > 4096 or any(ord(c) < 32 for c in q[k])
            for k in ("startpoint", "endpoint")
        )
    ):
        raise ValueError("expected ordered stages, exact pins and unique path sections")
    pairs = [(main, q.get("timing"))] + [
        (book.store.snapshot(q[k]), q.get(k + "_timing"))
        for k in ("via", "to")
        if k in q
    ]
    if len({s["stage"] for s, _ in pairs}) != len(pairs) or any(
        not s.get("stage") or not s.get(k) or s[k] != main.get(k)
        for s, _ in pairs
        for k in _IDENTITY
    ):
        raise ValueError(
            "path trace requires distinct stages of one design, revision and run"
        )
    rows = []
    for base, extra in pairs:
        child = type(book)(book.store, q)
        result = _row(child, base, extra, sections)
        prefix = base["stage"] + "."
        book.missing.extend(prefix + reason for reason in child.missing)
        book.proof.update({prefix + key: value for key, value in child.proof.items()})
        if result:
            rows.append(result)
    if book.missing:
        return {}
    answer = dict(
        startpoint=q["startpoint"],
        endpoint=q["endpoint"],
        check=q["check"],
        stages=rows,
    )
    if len(rows) > 1:
        if len({(r["group"], r["corner"]) for r in rows}) != 1:
            book.missing.append("path_trace.group_or_corner")
            return {}
        answer.update(
            slack_change_ns=rows[-1]["slack_ns"] - rows[0]["slack_ns"],
            domain="observed last minus first, stage conditions may differ, no causal inference",
        )
    return answer
