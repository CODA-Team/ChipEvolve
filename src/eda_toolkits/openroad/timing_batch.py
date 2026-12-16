"""One read-only STA context, separate reports for exact endpoint pairs."""

import json
import math
from decimal import Decimal

from .sta_inputs import directed_options

MAX_PAIRS = 256
_FIELDS = (
    "startpoint",
    "endpoint",
    "path_type",
    "source_clock",
    "target_clock",
    "source_clock_edge",
    "target_clock_edge",
)


def _literal(text):
    return "[encoding convertfrom utf-8 [binary format H* " + text.encode().hex() + "]]"


def batch_commands(pairs, output):
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= MAX_PAIRS:
        raise ValueError(f"expected 1..{MAX_PAIRS} directed timing pairs")
    lines = [f"set batch [open {_literal(output)} wb]", "puts $batch {[}"]
    for index, item in enumerate(pairs):
        if (
            not isinstance(item, dict)
            or set(item) != {"startpoint", "endpoint", "path_type"}
            or item["path_type"] not in ("max", "min")
            or any(not isinstance(v, str) or not v.strip() for v in item.values())
        ):
            raise ValueError("invalid directed timing pair")
        resolve, flags = directed_options(
            dict(from_pin=item["startpoint"], to_pin=item["endpoint"]), _literal
        )
        # Keep failed lookups local. A tool or IO error fails the job and retains its log.
        prefix = ("," if index else "") + "[" + str(index) + ","
        lines.extend(
            [
                "puts -nonewline $batch {" + prefix + "}",
                "if {[catch {",
                *resolve,
                "} lookup_error]} {",
                'puts stderr "Unavailable timing pair: $lookup_error"',
                "puts $batch {null]}",
                "} else {",
                "sta::redirect_file_begin pair.json",
                f"report_checks -path_delay {item['path_type']} -group_path_count 20 "
                f"-endpoint_path_count 1 {flags} -format json -digits 6",
                "sta::redirect_file_end",
                "set pair [open pair.json rb]",
                "fcopy $pair $batch",
                "close $pair",
                "puts $batch {]}",
                "}",
            ]
        )
    return [*lines, "puts $batch {]}", "close $batch"]


def _ps(seconds):
    if type(seconds) not in (int, Decimal):
        raise ValueError("missing native timing value")
    value = float(seconds * 10**12)
    if not math.isfinite(value) or (seconds and not value):
        raise ValueError("out-of-range native timing value")
    return value


def _reading(payload, target):
    if payload is None:
        return dict(reason="unresolved_pin")
    if not isinstance(payload, dict) or not isinstance(payload.get("checks"), list):
        raise ValueError("invalid timing report")
    rows = payload["checks"]
    if len(rows) != 1:
        return dict(reason="ambiguous_report" if rows else "no_reported_path")
    row = rows[0]
    if not isinstance(row, dict) or row.get("type") not in ("check", "output_delay"):
        raise ValueError("invalid native timing check")
    if (
        any(row.get(k) != target[k] for k in _FIELDS)
        or row.get("path_group") != target["group"]
    ):
        return dict(reason="different_context")
    points = row.get("source_path")
    if (
        not isinstance(points, list)
        or len(points) < 2
        or any(
            not isinstance(p, dict) or not isinstance(p.get("pin"), str) or not p["pin"]
            for p in points
        )
        or points[0]["pin"] != target["startpoint"]
        or points[-1]["pin"] != target["endpoint"]
    ):
        raise ValueError("invalid native data path")
    for point in points:
        _ps(point.get("arrival"))
    return dict(
        slack_ps=_ps(row.get("slack")),
        arrival_ps=_ps(row.get("data_arrival_time")),
        required_ps=_ps(row.get("required_time")),
        point_count=len(points),
    )


def parse_batch(raw, targets):
    """Retain the native report byte-for-byte. Bind each reading to its JSON pointer."""
    payload = json.loads(raw, parse_float=Decimal)
    if not isinstance(payload, list) or len(payload) != len(targets) or not targets:
        raise ValueError("directed timing report count mismatch")
    results = []
    for index, (pair, target) in enumerate(zip(payload, targets)):
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or type(pair[0]) is not int
            or pair[0] != index
        ):
            raise ValueError("directed timing report order mismatch")
        reading = _reading(pair[1], target)
        results.append(dict(reading, json_pointer=f"/{index}/1"))
    return results
