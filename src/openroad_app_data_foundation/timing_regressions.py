"""Compare unique stored path keys. Keep sample extrema distinct from paired changes."""

import math
from collections import defaultdict
from decimal import Decimal, localcontext

from .facts import _digest
from .identity import is_query_snapshot
from .inspections import _inputs
from .metadata import TIME_TO_NS

_KEY = (
    "startpoint",
    "endpoint",
    "check",
    "group",
    "corner",
    "analysis",
    "path_type",
    "source_clock",
    "target_clock",
    "source_clock_edge",
    "target_clock_edge",
)


class _Incomplete(Exception):
    """A bad record could change the ranking. Do not silently drop it."""


def _ps(row, field, *, point=False):
    unit = row.get("time_unit") or row.get("unit") or ("s" if point else None)
    value = row.get(field)
    if (
        type(value) not in (int, float)
        or (isinstance(value, float) and not math.isfinite(value))
        or not isinstance(unit, str)
        or unit not in TIME_TO_NS
    ):
        raise _Incomplete(field)
    return Decimal(str(value)) * Decimal(str(TIME_TO_NS[unit])) * 1000


def _number(value):
    result = float(value)
    if not math.isfinite(result) or (value and not result):
        raise _Incomplete("out_of_range")
    return result


def _report(row, reports, source_index=None):
    refs = [
        r for r in row.get("evidence", []) if r.get("category") == "raw_timing_report"
    ]
    if len(refs) != 1:
        raise _Incomplete("report_reference")
    ref = refs[0]
    key = (ref.get("artifact_id"), ref.get("sha256"))
    detail = ref.get("detail") or {}
    if not isinstance(detail, dict):
        raise _Incomplete("report_locator")
    index = detail.get("path_index")
    if source_index is not None and (
        detail.get("section", "source_path") != "source_path"
        or detail.get("section_index", source_index) != source_index
        or detail.get("point", row["ordinal"]) != row["ordinal"]
    ):
        raise _Incomplete("point_locator")
    if (
        key not in reports
        or type(index) is not int
        or index < 0
        or any(
            ref.get(k, reports[key].get(k)) != reports[key].get(k)
            for k in ("logical_path", "category")
        )
    ):
        raise _Incomplete("report_identity")
    return key, index


def _sample(book, snap, label, checks):
    ctx = snap.get("run_summary", {}).get("timing_context") or {}
    if (
        not ctx
        or is_query_snapshot(snap)
        or ctx.get("requested_filters")
        or snap.get("coverage", {}).get("timing") != "parsed"
        or not ctx.get("executor")
        or type(ctx.get("ideal_clocks")) is not bool
        or not ctx.get("libraries")
        or not ctx.get("constraints")
    ):
        raise _Incomplete("original_timing_context")
    _inputs(book, snap, label + ".inputs")
    if book.missing:
        raise _Incomplete("input_sources")
    artifacts = snap["source_artifacts"]
    hashes = {
        r["logical_path"]: r["sha256"] for r in artifacts if r.get("logical_path")
    }
    conditions = dict(
        ideal_clocks=ctx["ideal_clocks"],
        parasitic_mode=ctx.get("parasitic_mode"),
        constraints=hashes.get(ctx["constraints"]),
        libraries=[hashes.get(name) for name in ctx["libraries"]],
        executor=ctx["executor"],
        clocks=ctx.get("clocks"),
        path_count_per_group=ctx.get("path_count_per_group"),
        path_count_per_endpoint=ctx.get("path_count_per_endpoint"),
        rc_script=hashes.get(ctx.get("rc_script")),
        parasitics=hashes.get(ctx.get("parasitics")),
        global_routing_segments=hashes.get(ctx.get("global_routing_segments")),
    )
    reports = {
        (r["artifact_id"], r["sha256"]): r
        for r in artifacts
        if r.get("category") == "raw_timing_report"
    }
    groups = {c: defaultdict(list) for c in checks}
    sid = snap["snapshot_id"]
    seen, ids, evidence = set(), set(), []
    paths = book.store.filtered(sid, "timing_paths")
    count = snap["run_summary"].get("timing_path_count", len(paths))
    if type(count) is not int or count != len(paths):
        raise _Incomplete("sample_count")
    for row in paths:
        check = row.get("check")
        if check not in ("setup", "hold"):
            raise _Incomplete("check")
        if check not in groups:
            continue
        key = tuple(row.get(k) for k in _KEY)
        pid = row.get("path_id")
        if (
            not all(isinstance(v, str) and v.strip() for v in (*key, pid))
            or pid in ids
            or row.get("snapshot_id", sid) != sid
            or row["path_type"] != {"setup": "max", "hold": "min"}[check]
            or any(ctx.get(k) and ctx[k] != row[k] for k in ("analysis", "corner"))
            or any(
                row[k] not in ("rise", "fall")
                for k in ("source_clock_edge", "target_clock_edge")
            )
        ):
            raise _Incomplete("path_identity")
        origin = _report(row, reports)
        if origin in seen:
            raise _Incomplete("duplicate_report_row")
        seen.add(origin)
        ids.add(pid)
        slack = _ps(row, "slack")
        _number(slack)
        evidence.append((key, pid, origin, str(slack)))
        groups[check][key].append(dict(path=row, slack=slack, origin=origin))
    if any(not g for g in groups.values()):
        raise _Incomplete("empty_sample")
    book.cite(
        snap,
        label + ".sample",
        [reports[k] for k in sorted({k for k, _ in seen})],
        count=len(evidence),
        path_count_per_group=conditions["path_count_per_group"],
        path_count_per_endpoint=conditions["path_count_per_endpoint"],
        negative_gaps={},
        key=list(_KEY),
        sample_sha256=_digest(sorted(evidence)),
        selection="unique on both sides, ascending signed slack change then full key",
    )
    return groups, conditions, reports


def _locator(entry):
    (artifact_id, _), index = entry["origin"]
    return dict(artifact_id=artifact_id, path_index=index)


def _stats(groups, other, paired, gaps, worksheet):
    endpoints = {k[:2] for k in other}
    counts = dict(absent_endpoints=0, different_context=0, ambiguous=0)
    rows = []
    for key, entries in groups.items():
        if key not in paired:
            reason = (
                "ambiguous"
                if key in other or (worksheet and len(entries) != 1)
                else (
                    "different_context" if key[:2] in endpoints else "absent_endpoints"
                )
            )
            counts[reason] += len(entries)
            for entry in entries:
                if entry["slack"] < 0:
                    gaps.append(
                        dict(
                            reason=reason,
                            **(dict(report=_locator(entry)) if worksheet else {}),
                            path_id=entry["path"]["path_id"],
                            slack_ps=_number(entry["slack"]),
                            **dict(zip(_KEY, key)),
                        )
                    )
        for entry in entries:
            rows.append((entry["slack"], key, entry["path"]["path_id"]))
    gaps.sort(
        key=lambda row: (row["slack_ps"], tuple(row[k] for k in _KEY), row["path_id"])
    )
    value, key, pid = min(rows)
    return dict(
        count=len(rows),
        unpaired=counts,
        negative=sum(s < 0 for s, _, _ in rows),
        unmatched_negative=sum(s < 0 and k not in paired for s, k, _ in rows),
        worst=dict(
            slack_ps=_number(value),
            path_id=pid,
            paired=key in paired,
            ties=sum(s == value for s, _, _ in rows),
            **dict(zip(_KEY, key)),
        ),
    )


def _sequence(book, snap, reports, entry, label):
    row = entry["path"]
    pid = row["path_id"]
    points = book.store.filtered(
        snap["snapshot_id"],
        "timing_points",
        where="json_extract(payload,'$.path_id')=?",
        params=[pid],
    )
    if any(type(p.get("ordinal")) is not int or p["ordinal"] < 0 for p in points):
        raise _Incomplete("ordinal")
    points.sort(key=lambda p: p["ordinal"])
    ids = [p.get("point_id") for p in points]
    data = [p for p in points if p.get("path_section") == "source_path"]
    if (
        len(data) < 2
        or row.get("point_ids") != ids
        or not all(isinstance(pid, str) and pid for pid in ids)
        or len(set(ids)) != len(ids)
        or len({p["ordinal"] for p in points}) != len(points)
        or any(
            not isinstance(p.get("pin_name"), str)
            or not p["pin_name"]
            or not isinstance(p.get("instance_name"), str)
            or _report(p, reports, i) != entry["origin"]
            for i, p in enumerate(data)
        )
        or (data[0]["pin_name"], data[-1]["pin_name"])
        != (row["startpoint"], row["endpoint"])
    ):
        raise _Incomplete("point_sequence")
    times = [_ps(p, "arrival", point=True) for p in data]
    values = dict(
        slack=entry["slack"],
        required=_ps(row, "required_time"),
        arrival=_ps(row, "data_arrival_time"),
        first=times[0],
        cell=Decimal(0),
        wire=Decimal(0),
    )
    arcs = defaultdict(list)
    for i, (a, b) in enumerate(zip(data, data[1:])):
        same = a["instance_name"] and a["instance_name"] == b["instance_name"]
        kind = "cell" if same else "wire"
        inc = times[i + 1] - times[i]
        arcs[(a["pin_name"], b["pin_name"], kind)].append(inc)
        values[kind] += inc
    values["arrival_residual"] = values["arrival"] - times[-1]
    book.cite(
        snap,
        label,
        row["evidence"],
        path_id=pid,
        sequence_sha256=_digest(data),
        point_count=len(data),
        section="source_path",
        classification="cell iff same nonempty adjacent instance, otherwise wire",
    )
    return values, [p["pin_name"] for p in data], arcs


def _breakdown(key, left, right):
    a, pins, arcs = left
    b, new_pins, new_arcs = right
    delta = {k: b[k] - v for k, v in a.items()}
    sign = 1 if key[2] == "setup" else -1
    delta["slack_residual"] = delta["slack"] - sign * (
        delta["required"] - delta["arrival"]
    )
    shared = []
    for k in arcs.keys() & new_arcs.keys():
        if len(arcs[k]) == len(new_arcs[k]) == 1:
            shared.append((sign * (new_arcs[k][0] - arcs[k][0]), k))
    adverse = None
    if shared:
        loss, (source, target, kind) = min(shared, key=lambda x: (-x[0], x[1]))
        if loss > 0:
            adverse = dict(
                from_pin=source,
                to_pin=target,
                kind=kind,
                increment_change_ps=_number(sign * loss),
            )
    return dict(
        **dict(zip(_KEY, key)),
        before_ps=_number(a["slack"]),
        after_ps=_number(b["slack"]),
        delta_ps={k: _number(v) for k, v in delta.items()},
        same_pin_sequence=pins == new_pins,
        shared_segments=len(shared),
        most_adverse_segment=adverse,
    )


def _compare(book, snaps, samples, check):
    left, right = [s[0][check] for s in samples]
    pairs = {
        k for k in left.keys() & right.keys() if len(left[k]) == len(right[k]) == 1
    }
    ranked = sorted((right[k][0]["slack"] - left[k][0]["slack"], k) for k in pairs)
    worksheet = book.query.get("coverage") == "negative"
    before, after = [
        _stats(
            group,
            other,
            pairs,
            book.proof[side + ".sample"]["negative_gaps"].setdefault(check, []),
            worksheet,
        )
        for group, other, side in ((left, right, "before"), (right, left, "after"))
    ]
    if worksheet:
        # Keep every already paired negative alongside the gaps. This lets a consumer
        # produce a complete worksheet without re-querying the ranked top paths.
        book.proof["after.sample"].setdefault("negative_pairs", {})[check] = [
            dict(
                **dict(zip(_KEY, key)),
                path_id=b["path"]["path_id"],
                slack_ps=_number(b["slack"]),
                report=_locator(b),
                before_path_id=a["path"]["path_id"],
                before_ps=_number(a["slack"]),
                before_report=_locator(a),
            )
            for _, key in ranked
            for a, b in [(left[key][0], right[key][0])]
            if b["slack"] < 0
        ]
    elif not pairs:
        # Preserve counts and extrema in the full receipt when no change can be inferred.
        book.proof["before.sample"].setdefault("unmatched", {})[check] = before
        book.proof["after.sample"].setdefault("unmatched", {})[check] = after
        raise _Incomplete(check + ".no_unique_pairs")
    changed = [k for delta, k in ranked if delta < 0]
    selected = changed[: int(book.query.get("limit", "1"))]
    new = sorted(
        (right[k][0]["slack"], k)
        for k in changed
        if right[k][0]["slack"] < 0 <= left[k][0]["slack"]
    )
    # Largest decline and most negative newly failing check often differ.
    focus = new[0][1] if new else None
    keys = selected + ([focus] if focus and focus not in selected else [])
    rows = []
    for i, key in enumerate(keys):
        readings = []
        for snap, group, sample, label in zip(
            snaps, (left, right), samples, ("before", "after")
        ):
            readings.append(
                _sequence(book, snap, sample[2], group[key][0], f"{label}.{check}.{i}")
            )
        rows.append(_breakdown(key, *readings))
    if book.missing:
        raise _Incomplete("source")
    return dict(
        before=before,
        after=after,
        paired=len(pairs),
        worsened=len(changed),
        improved=sum(d > 0 for d, _ in ranked),
        unchanged=sum(d == 0 for d, _ in ranked),
        newly_negative=len(new),
        worst_new_negative=rows[keys.index(focus)] if focus else None,
        same_worst_pair=before["worst"]["paired"]
        and all(before["worst"][k] == after["worst"][k] for k in _KEY),
        regressions=rows[: len(selected)],
    )


def review(book, main, dest):
    check = book.query.get("check", "both")
    checks = ("setup", "hold") if check == "both" else (check,)
    snaps = main, dest
    try:
        with localcontext() as ctx:
            ctx.prec = 700
            samples = [
                _sample(book, snap, label, checks)
                for snap, label in zip(snaps, ("before", "after"))
            ]
            a, b = [s[1] for s in samples]
            return dict(
                from_stage=main["stage"],
                to_stage=dest["stage"],
                changed_conditions=[k for k in a if a[k] != b[k]],
                conditions=[
                    dict(
                        ideal_clocks=s["ideal_clocks"],
                        parasitic_mode=s["parasitic_mode"],
                    )
                    for s in (a, b)
                ],
                checks={c: _compare(book, snaps, samples, c) for c in checks},
                domain="stored samples only, after minus before in ps, conditions may differ, no causal inference",
            )
    except _Incomplete as exc:
        book.missing.append("timing_regressions." + str(exc))
        return {}
