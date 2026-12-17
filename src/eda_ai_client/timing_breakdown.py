"""Explain negative sample changes using authenticated-by-digest native reports."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from collections import defaultdict
from decimal import Decimal, localcontext
from pathlib import Path

from .client import EdaAiClient, EdaAiError
from .sheet import _load, _unique
from .timing import replay_timing

_FIELDS = (
    "startpoint",
    "endpoint",
    "path_type",
    "source_clock",
    "target_clock",
    "source_clock_edge",
    "target_clock_edge",
)


def _check(valid, label):
    if not valid:
        raise EdaAiError("inconsistent timing breakdown: " + label)


def _invalid(value):
    raise ValueError("invalid timing number")


def _seconds(value):
    if type(value) not in (int, Decimal):
        raise ValueError("expected native seconds")
    number = Decimal(value)
    if not number.is_finite() or (number and not -336 <= number.adjusted() <= 296):
        raise ValueError("invalid native time")
    return number * 10**12


def _number(value):
    result = float(value)
    _check(math.isfinite(result) and (not value or result), "out of range")
    return result or 0.0


def _reference(ref):
    sha = ref["sha256"]
    _check(
        isinstance(sha, str)
        and re.fullmatch("[a-f0-9]{64}", sha)
        and all(
            isinstance(ref[k], str) and ref[k].strip() and ref[k] not in (".", "..")
            for k in ("run_id", "artifact_id")
        ),
        "report reference",
    )
    return sha


def _raw(directory, ref, client):
    sha = ref["sha256"]
    path = directory / (sha + ".json")
    if directory.is_symlink() or path.is_symlink():
        raise ValueError("use a private report directory without symlinks")
    if path.is_file():
        raw = path.read_bytes()
    else:
        if client is None:
            raise ValueError("missing offline timing report " + sha)
        raw = client.artifact_bytes(ref["run_id"], ref["artifact_id"])
        _check(hashlib.sha256(raw).hexdigest() == sha, "downloaded report digest")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(dir=directory) as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            try:
                os.link(stream.name, path)
            except FileExistsError:
                _check(
                    not path.is_symlink()
                    and path.is_file()
                    and path.read_bytes() == raw,
                    "concurrent report change",
                )
    _check(hashlib.sha256(raw).hexdigest() == sha, "saved report digest")
    return json.loads(
        raw, parse_float=Decimal, parse_constant=_invalid, object_pairs_hook=_unique
    ), len(raw)


def _native(record, row, side, load):
    before = side == "before"
    loc = row["before_report" if before else "report"]
    proof = record["stored"]["data"]["proof"]
    inputs = proof[side + ".inputs"]
    conditions = inputs["conditions"]
    _check(
        inputs["snapshot"] == proof[side + ".sample"]["snapshot"]
        and all(conditions[k] == row[k] for k in ("analysis", "corner")),
        "analysis or corner",
    )
    directed = before and row["source"] == "directed"
    if directed:
        (ref,) = record["result"]["evidence"]
        index = int(loc["json_pointer"].split("/")[1])
        _check(ref["artifact_id"] == loc["artifact_id"], "directed reference")
        batch, size = load(ref)
        readings = record["result"]["data"]["baselines"]
        _check(
            size == ref["size_bytes"]
            and isinstance(batch, list)
            and len(batch) == len(readings),
            "batch size",
        )
        pair = batch[index]
        _check(
            isinstance(pair, list)
            and len(pair) == 2
            and type(pair[0]) is int
            and pair[0] == index,
            "batch order",
        )
        checks = pair[1]["checks"]
        _check(isinstance(checks, list) and len(checks) == 1, "directed check")
        path = checks[0]
    else:
        (ref,) = [
            r
            for r in proof[side + ".sample"]["sources"]
            if r["artifact_id"] == loc["artifact_id"]
        ]
        _check(ref["category"] == "raw_timing_report", "stored reference")
        report, _ = load(ref)
        checks = report["checks"]
        _check(isinstance(checks, list), "stored checks")
        path = checks[loc["path_index"]]
    _check(
        path["type"] in ("check", "output_delay", "gated_clk")
        and all(path[k] == row[k] for k in _FIELDS)
        and path["path_group"] == row["group"],
        "native path identity",
    )
    points = path["source_path"]
    _check(
        isinstance(points, list)
        and len(points) >= 2
        and points[0]["pin"] == row["startpoint"]
        and points[-1]["pin"] == row["endpoint"],
        "data path endpoints",
    )
    times = []
    pins = []
    for point in points:
        _check(
            isinstance(point["pin"], str)
            and point["pin"].strip()
            and isinstance(point["instance"], str),
            "data point",
        )
        times.append(_seconds(point["arrival"]))
        pins.append(point["pin"])
    values = dict(
        slack=_seconds(path["slack"]),
        required=_seconds(path["required_time"]),
        arrival=_seconds(path["data_arrival_time"]),
        first=times[0],
        cell=Decimal(0),
        wire=Decimal(0),
    )
    _check(
        _number(values["slack"]) == row["before_ps" if before else "slack_ps"],
        "reported slack",
    )
    if directed:
        _check(
            len(points) == readings[index]["point_count"]
            and all(
                _number(values[k]) == row["before_" + k + "_ps"]
                for k in ("arrival", "required")
            ),
            "directed readings",
        )
    arcs = defaultdict(list)
    for i, (a, b) in enumerate(zip(points, points[1:])):
        kind = "cell" if a["instance"] and a["instance"] == b["instance"] else "wire"
        inc = times[i + 1] - times[i]
        arcs[(pins[i], pins[i + 1], kind)].append(inc)
        values[kind] += inc
    values["arrival_residual"] = values["arrival"] - times[-1]
    return path["type"], values, pins, arcs


def _explain(row, before, after):
    check, a, pins, old = before
    other, b, new_pins, new = after
    _check(check == other, "native check type changed")
    sign = 1 if row["check"] == "setup" else -1
    delta = {k: b[k] - v for k, v in a.items()}
    _check(_number(delta["slack"]) == row["delta_ps"], "signed slack change")
    delta["slack_residual"] = delta["slack"] - sign * (
        delta["required"] - delta["arrival"]
    )
    impacts = dict(
        required=sign * delta["required"], slack_residual=delta["slack_residual"]
    )
    for k in ("first", "cell", "wire", "arrival_residual"):
        impacts[k] = -sign * delta[k]
    shared = [
        (sign * (new[k][0] - old[k][0]), k)
        for k in old.keys() & new.keys()
        if len(new[k]) == len(old[k]) == 1
    ]
    adverse = None
    if shared:
        loss, (source, target, kind) = min(shared, key=lambda item: (-item[0], item[1]))
        if loss > 0:
            adverse = dict(
                from_pin=source,
                to_pin=target,
                kind=kind,
                increment_change_ps=_number(sign * loss),
            )
    breakdown = dict(
        before_ps=row["before_ps"],
        after_ps=row["slack_ps"],
        check=row["check"],
        delta_ps={k: _number(v) for k, v in delta.items()},
        slack_contributions_ps={k: _number(v) for k, v in impacts.items()},
        same_pin_sequence=pins == new_pins,
        shared_segments=len(shared),
        most_adverse_segment=adverse,
    )
    return breakdown, shared


def _focus(rows, kind):
    known = [r for r in rows if r["check"] == kind and "breakdown" in r]

    paths = {}

    def pick(field, flag):
        row = min(
            (r for r in known if flag(r)),
            key=lambda r: (r[field], r["path_id"]),
            default=None,
        )
        if row is None:
            return None
        paths[row["path_id"]] = {
            k: row[k] for k in ("source", "startpoint", "endpoint", "breakdown")
        }
        return row["path_id"]

    return dict(
        worst_new=pick("slack_ps", lambda r: r["newly_negative"]),
        largest_loss=pick("delta_ps", lambda r: r["delta_ps"] < 0),
        paths=paths,
    )


def explain_timing(
    raw: bytes,
    receipt: str,
    *,
    reports: Path,
    client: EdaAiClient | None = None,
    segments: bool = False,
) -> dict:
    """Recompute loss components from a trusted review. Optional client may only GET reports.

    Keep the directory with the saved review. Without a client all report
    bytes must be present locally. No execution, polling or import occurs.
    Request segments to support repeated-segment rankings in focus_timing.
    The extra index is separate from the saved rows and brief.
    """
    try:
        result = replay_timing(raw, receipt)
        if type(segments) is not bool:
            raise ValueError("segments must be boolean")
        if segments:
            result["adverse_segments"] = {}
        record = _load(raw)
        cache = {}

        def load(ref):
            key = _reference(ref)
            if key not in cache:
                cache[key] = _raw(Path(reports), ref, client)
            return cache[key]

        with localcontext() as ctx:
            ctx.prec = 700
            for row in result["rows"]:
                _check("breakdown" not in row, "unexpected saved breakdown")
                if "before_ps" in row:
                    row["breakdown"], shared = _explain(
                        row,
                        _native(record, row, "before", load),
                        _native(record, row, "after", load),
                    )
                    if segments:
                        # Keep exact per-path slack effects through ranking and thresholding.
                        result["adverse_segments"][row["path_id"]] = [
                            dict(from_pin=a, to_pin=b, kind=kind, signed_ps=str(-loss))
                            for loss, (a, b, kind) in sorted(shared)
                            if loss > 0
                        ]
        summary = result["summary"]
        summary["breakdown"] = {
            kind: _focus(result["rows"], kind) for kind in summary["checks"]
        }
        summary["report_sha256"] = sorted(cache)
        return result
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise EdaAiError("incomplete native timing evidence") from exc
