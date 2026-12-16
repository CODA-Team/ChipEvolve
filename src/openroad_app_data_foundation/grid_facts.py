"""Rank a declared routing grid, then join the selected cells to the same placement."""

from __future__ import annotations

import hashlib
import heapq
import math
import re
from functools import lru_cache
from pathlib import Path

from .congestion import _layer_order
from .identity import is_query_snapshot

# The facts interface returns at most ten rows per question. Top ten on each
# layer therefore suffice for any supported subset, including overlapping layers.
_MAX_ROWS = 10
_LAYER = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")


def _identity(path):
    s = path.stat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def _axis(values):
    if not values or set(values) != set(range(len(values))):
        raise ValueError("missing grid indices")
    axis = [values[k] for k in range(len(values))]
    if any(x >= y for x, y in zip(axis, axis[1:])):
        raise ValueError("inconsistent grid coordinates")
    return axis


@lru_cache(maxsize=8)
def _scan(path, identity, expected):
    """Validate, hash and rank the same stream. Do not retain individual cells."""
    x, y, layers, seen = {}, {}, {}, {}
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for line_no, line in enumerate(stream, 1):
            digest.update(line)
            cols = line.split(b"\t")
            if len(cols) != 8:
                raise ValueError(f"invalid grid row {line_no}")
            key = cols[0]
            if key not in layers:
                name = key.decode("ascii")
                if not _LAYER.fullmatch(name):
                    raise ValueError("invalid layer name")
                layers[key] = [name, 0, 0, 0.0, []]
                seen[key] = {}
            layer = layers[key]
            xi, yi, lx, ly = map(int, cols[1:5])
            if (
                xi < 0
                or yi < 0
                or x.setdefault(xi, lx) != lx
                or y.setdefault(yi, ly) != ly
            ):
                raise ValueError(f"inconsistent grid axes at row {line_no}")
            # Sparse chunks keep an invalid large index from triggering a large allocation.
            chunk = (xi, yi // 64)
            bit = 1 << (yi % 64)
            previous = seen[key].get(chunk, 0)
            if previous & bit:
                raise ValueError(f"duplicate grid cell at row {line_no}")
            seen[key][chunk] = previous | bit
            cap, use, over = map(float, cols[5:])
            ratio = use / cap if cap else 0.0
            if (
                min(cap, use, over) < 0
                or not math.isfinite(cap + use + over)
                or not math.isfinite(ratio)
                or (over > 0) != (use > cap)
                or not math.isclose(over, max(0, use - cap), abs_tol=1e-9)
            ):
                raise ValueError(f"invalid grid measurement at row {line_no}")
            layer[1] += 1
            layer[2] += over > 0
            layer[3] += over
            rank = (over, ratio, -xi, -yi, line_no, cap, use)
            heap = layer[4]
            if len(heap) < _MAX_ROWS:
                heapq.heappush(heap, rank)
            elif rank > heap[0]:
                heapq.heapreplace(heap, rank)
    if digest.hexdigest() != expected or _identity(path) != identity:
        raise ValueError("grid differs from producer digest or changed during read")
    xs, ys = _axis(x), _axis(y)
    if any(
        n != len(xs) * len(ys) or not math.isfinite(total)
        for _, n, _, total, _ in layers.values()
    ):
        raise ValueError("grid layer missing cells or invalid total")
    return (
        xs,
        ys,
        {
            name: (n, npositive, total, top)
            for name, n, npositive, total, top in layers.values()
        },
    )


def _report(snapshot, root):
    context = snapshot.get("run_summary", {}).get("timing_context", {})
    producer = context.get("producer", {}) if isinstance(context, dict) else {}
    if not isinstance(producer, dict) or not isinstance(
        producer.get("artifacts", {}), dict
    ):
        raise ValueError("invalid source declaration")
    if (
        root is None
        or is_query_snapshot(snapshot)
        or producer.get("native_run_id") != snapshot["run_id"]
        or producer.get("design") != snapshot["design_id"]
        or producer.get("variant", snapshot["revision_id"]) != snapshot["revision_id"]
    ):
        return None
    filename = snapshot["stage"] + ".congestion.tsv"
    choices = [
        (key, entry)
        for key, entry in producer.get("artifacts", {}).items()
        if Path(key).name == filename and Path(key).parts[:1] == ("reports",)
    ]
    if len(choices) != 1:
        return None
    relative, declared = choices[0]
    parts = Path(relative).parts
    if (
        relative != "/".join(parts)
        or ".." in parts
        or len(parts) != 5
        or parts[2:4]
        != (
            snapshot["design_id"],
            snapshot["revision_id"],
        )
    ):
        return None
    base = Path(root).resolve()
    path = (base / relative).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        return None
    if not isinstance(declared, dict) or type(declared.get("size_bytes")) is not int:
        raise ValueError("invalid grid declaration")
    digest = declared.get("sha256")
    identity = _identity(path)
    if (
        not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or identity[2] != declared.get("size_bytes")
    ):
        raise ValueError("invalid grid declaration or size")
    axes = _scan(path, identity, digest)
    if _identity(path) != identity:
        raise ValueError("grid changed during read")
    return axes, dict(relative_path=relative, sha256=digest, size_bytes=identity[2])


def read(book, snapshot, root):
    from .inspections import _COORDS, _regions_dbu, _scale

    names = book.query["layers"].split(",")
    if len(set(names)) != len(names) or not all(_LAYER.fullmatch(k) for k in names):
        raise ValueError("expected distinct, exact routing layer names")
    report = _report(snapshot, root)
    if not report:
        book.missing.append("grid.unique_declared_stage_report")
        return {}
    (xs, ys, layers), source = report
    if missing := set(names) - layers.keys():
        book.missing.extend("grid.missing_layer." + name for name in sorted(missing))
        return {}
    scale = _scale(snapshot)
    die = snapshot["run_summary"].get("die_bbox", {})
    if (
        any(type(die.get(k)) is not int for k in _COORDS)
        or xs[0] != die["x_min"]
        or ys[0] != die["y_min"]
        or xs[-1] >= die["x_max"]
        or ys[-1] >= die["y_max"]
    ):
        raise ValueError("grid does not cover the declared die")
    xs = xs + [die["x_max"]]
    ys = ys + [die["y_max"]]
    ranked = []
    for name in names:
        for over, ratio, mx, my, line, cap, use in layers[name][3]:
            ranked.append(
                ((-over, -ratio, _layer_order(name), -mx, -my, name), line, cap, use)
            )
    rows = []
    for order, line, cap, use in sorted(ranked)[: int(book.query.get("limit", "1"))]:
        over, ratio, _, xi, yi, name = order
        box = [xs[xi], ys[yi], xs[xi + 1], ys[yi + 1]]
        row = dict(
            layer=name,
            x_index=xi,
            y_index=yi,
            capacity=cap,
            usage=use,
            overflow=-over,
            utilization=-ratio,
            bbox_dbu=box,
            bbox_um=[v / scale for v in box],
            source_line=line,
        )
        rows.append(row)
    if book.query["task"] == "hotspots":
        regions = {f"region.{i}": r["bbox_dbu"] for i, r in enumerate(rows)}
        checked = _regions_dbu(book, snapshot, regions, True)
        if not book.missing:
            for i, row in enumerate(rows):
                row["overlap"] = checked[f"region.{i}"]
    refs = [
        s
        for s in snapshot.get("source_artifacts", [])
        if s.get("category") == "raw_flow_metadata"
        and s.get("logical_path") == "inputs/native_manifest.json"
    ]
    if len(refs) != 1:
        book.missing.append("grid.unique_producer_manifest")
    counts = {k: layers[k][0] for k in names}
    book.cite(
        snapshot,
        "grid",
        refs,
        grid=source,
        counts=counts,
        dbu_per_micron=scale,
        selected_lines=[row["source_line"] for row in rows],
        ranking="overflow desc, utilization desc (zero capacity uses zero), natural layer and x/y index asc",
        coverage="complete rectangular grid per requested layer, ranked even when overflow is zero",
    )
    if book.missing:
        return {}
    return dict(
        cells=rows,
        cell_count=sum(counts.values()),
        overflow_cell_count=sum(layers[k][1] for k in names),
        total_overflow=math.fsum(layers[k][2] for k in names),
    )
