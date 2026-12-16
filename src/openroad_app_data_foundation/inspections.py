"""Bounded reads of an entire indexed population, or an exact object and its joins."""

import json
import math
import re
from collections import Counter

from .discovery import list_objects
from .engineering import _entity, _path_objects, net_engineering, point_extrema
from .instance_changes import instance_changes
from .metadata import placement_geometry

TASKS = {
    "pin_counts": ({"members"}, {"members"}),
    "receivers": ({"name", "limit"}, {"name"}),
    "largest": ({"limit"}, set()),
    "nearest": ({"limit", "name"}, {"name"}),
    "fanout": ({"limit"}, set()),
    "movement": ({"name", "to"}, {"name", "to"}),
    "turnover": ({"to"}, {"to"}),
    "path_review": (
        {"physical", "check", "group", "corner", "startpoint", "endpoint"},
        {"check", "startpoint", "endpoint"},
    ),
    "path_history": (
        {"check", "group", "corner", "startpoint", "endpoint", "via", "to"},
        {"check", "startpoint", "endpoint", "to"},
    ),
    "net_history": ({"name", "via", "to"}, {"name", "to"}),
    "path_map": (
        {"physical", "check", "corner", "group", "startpoint", "endpoint"},
        set(),
    ),
    "peak_load": (
        {"physical", "check", "corner", "group", "startpoint", "endpoint"},
        {"startpoint", "endpoint"},
    ),
    "directed": ({"timing", "check", "endpoint"}, {"check", "endpoint"}),
}
_COORDS = ("x_min", "y_min", "x_max", "y_max")


def _cite(book, snap, label, requirements, **details):
    coverage = {k: snap.get("coverage", {}).get(k) for k in requirements}
    if any(v != "parsed" for v in coverage.values()):
        book.missing.append(label + ".coverage")
    refs = [
        ref
        for ref in snap.get("source_artifacts", [])
        if ref.get("category") == "raw_design_database"
    ]
    if len(refs) != 1:
        book.missing.append(label + ".database")
    book.cite(snap, label, refs, coverage=coverage, **details)


def _display_name(value):
    """Only normalize bus and generated-name escapes after unique lookup."""
    return re.sub(r"\\(?=[\[\]$])", "", value)


def _scale(snap):
    value = snap.get("run_summary", {}).get("dbu_per_micron")
    if type(value) is not int or value <= 0:
        raise ValueError("positive integer DBU per micron required")
    return value


def _placed(book, snap, name):
    sid = snap["snapshot_id"]
    obj = _entity(book.store, sid, name, "instance")
    attrs = obj.get("attributes", {})
    raw = book.store.physical(sid, obj["object_id"], routing_limit=1)
    box = raw.get("bbox") or {}
    if (
        any(type(box.get(k)) is not int for k in _COORDS)
        or box["x_min"] > box["x_max"]
        or box["y_min"] > box["y_max"]
    ):
        raw = dict(raw, bbox=None)
    geometry = placement_geometry(raw, _scale(snap))
    if not attrs.get("master") or not geometry["bbox_um_array"]:
        book.missing.append("instance.placement_or_master")
    return obj, geometry


def _members(book, snap):
    names = json.loads(book.query["members"])
    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= 10
        or any(not isinstance(n, str) or not n.strip() for n in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError("members must encode 1..10 distinct nonempty names")
    sid = snap["snapshot_id"]
    result = []
    ids = []
    for name in names:
        obj, geo = _placed(book, snap, name)
        if obj["object_id"] in ids:
            raise ValueError("members must resolve to distinct instances")
        ids.append(obj["object_id"])
        counts = Counter()
        for pin in book.store.filtered(
            sid,
            "entities",
            where="json_extract(payload,'$.parent_id')=? AND +json_extract(payload,'$.kind')='pin'",
            params=[obj["object_id"]],
        ):
            attr = pin.get("attributes", {})
            kind = attr.get("native_pin_signal_type")
            direction = attr.get("direction")
            if not kind or (
                kind == "SIGNAL" and direction not in ("INPUT", "OUTPUT", "INOUT")
            ):
                book.missing.append("pin_counts.native_classification")
                break
            if kind == "SIGNAL":
                counts[direction] += 1
        result.append(
            dict(
                name=_display_name(obj["name"]),
                master=obj.get("attributes", {}).get("master"),
                bbox_um=geo["bbox_um_array"],
                **{
                    "signal_" + k.lower() + "_pins": counts[k]
                    for k in ("INPUT", "OUTPUT", "INOUT")
                },
            )
        )
    _cite(
        book,
        snap,
        "instances",
        ("instances", "location", "pins", "pin_direction"),
        object_ids=ids,
        basis="native pin SigType SIGNAL, including unconnected pins, in request order",
    )
    return {"instances": result}


def _receivers(book, snap):
    sid = snap["snapshot_id"]
    limit = int(book.query.get("limit", "3"))
    row = net_engineering(
        book.store,
        sid,
        book.query["name"],
        dict(
            limit="10",
            instance_limit=str(limit),
            include_instances="1",
            include_physical="1",
        ),
    )
    group = row["load_instances"]
    tail = list_objects(
        book.store,
        sid,
        dict(
            kind="instance",
            connected_to=row["net"]["object_id"],
            net_role="load",
            sort="name",
            order="desc",
            limit=str(limit),
            fields="name",
        ),
    )
    geo = group["geometry"]
    if (
        row.get("availability")
        or row["driver_page"]["truncated"]
        or row["net"].get("fanout") != row["load_count"]
        or geo["status"] != "complete"
        or geo["matched_count"] != group["count"]
        or group["count"] != tail["count"]
    ):
        book.missing.append("receivers.complete_connections_and_geometry")
    _cite(
        book,
        snap,
        "receivers",
        ("instances", "pins", "location", "nets", "driver_loads"),
        object_id=row["net"]["object_id"],
        basis=group["count_basis"],
        geometry=geo["status"],
    )
    union = geo["bbox_union_um"]
    return dict(
        load_pin_count=row["load_count"],
        receiving_instance_count=group["count"],
        driver_pins=row["driver_pins"],
        first_instances=group["names"],
        last_instances=[
            o["name"].replace(chr(92), "") for o in reversed(tail["objects"])
        ],
        receiving_bbox_union_um=[union[k] for k in _COORDS] if union else None,
    )


def _ranking(book, snap, task):
    # Invalid candidates sort ahead of every valid result, including when the
    # caller asks for only one row. LEFT JOIN keeps missing placement visible.
    sid = snap["snapshot_id"]
    kind = "net" if task == "fanout" else "instance"
    limit = int(book.query.get("limit", "3"))
    declared = snap.get("run_summary", {}).get(kind + "_count")
    total = book.store.count_records(
        sid, "entities", where="json_extract(payload,'$.kind')=?", params=[kind]
    )
    connection = book.store.connection_for(sid)
    args = {"sid": sid, "limit": limit}
    if task == "fanout":
        required = ("nets", "driver_loads", "pins")
        query = """SELECT record_id,replace(json_extract(payload,'$.name'),char(92),'') AS name,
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
        candidates = book.store.count_records(
            sid,
            "entities",
            where="json_extract(payload,'$.kind')='net' AND json_extract(payload,'$.attributes.signal_type')='SIGNAL'",
        )
        basis = "SIGNAL nets by native load-pin count descending"
    else:
        required = ("instances", "location")
        scale = _scale(snap)
        candidates = total
        if task == "nearest":
            obj, geo = _placed(book, snap, book.query["name"])
            if not geo["bbox_um_array"]:
                return {}
            box = geo["bbox_dbu"]
            args.update(
                x=box["x_min"] + box["x_max"],
                y=box["y_min"] + box["y_max"],
                exclude=obj["object_id"],
            )
            score = "abs(x1+x2-:x)+abs(y1+y2-:y)"
            order = "score ASC,name ASC"
            exclude = "AND o.record_id!=:exclude"
            candidates -= 1
            basis = "bbox-center Manhattan distance ascending in half-DBU, excluding reference"
        else:
            score = "(x2-x1)*(y2-y1)"
            order = "score DESC,name DESC"
            exclude = ""
            basis = "placed bbox area descending in DBU squared"
        typed = " AND ".join(
            f"json_type(p.payload,'$.bbox.{k}')='integer'" for k in _COORDS
        )
        query = f"""WITH boxes AS (
             SELECT o.record_id, replace(json_extract(o.payload,'$.name'),char(92),'') AS name,
             json_extract(o.payload,'$.attributes.master') AS master,
             json_extract(p.payload,'$.bbox.x_min') AS x1,json_extract(p.payload,'$.bbox.y_min') AS y1,
             json_extract(p.payload,'$.bbox.x_max') AS x2,json_extract(p.payload,'$.bbox.y_max') AS y2,
             ({typed}) AS typed
             FROM records o LEFT JOIN records p ON p.snapshot_id=o.snapshot_id
             AND p.record_type='physical_context' AND p.record_id=o.record_id
             WHERE o.snapshot_id=:sid AND o.record_type='entities'
             AND json_extract(o.payload,'$.kind')='instance' {exclude})
             SELECT *, {score} AS score,
             CASE WHEN typed AND x1<=x2 AND y1<=y2 THEN 1 ELSE 0 END AS valid
             FROM boxes ORDER BY valid ASC,{order},record_id LIMIT :limit"""
    page = connection.execute(query, args).fetchall()
    _cite(
        book,
        snap,
        "ranking",
        required,
        indexed=total,
        declared=declared,
        candidates=candidates,
        basis=basis,
        name_tie="descending" if task == "largest" else "ascending",
        selected_ids=[r["record_id"] for r in page],
    )
    if (
        type(declared) is not int
        or total != declared
        or len(page) != min(candidates, limit)
        or any(
            not r["valid"] or not r["name"] or type(r["score"]) is not int for r in page
        )
    ):
        book.missing.append("ranking.unrankable_population")
        return {}
    rows = []
    for result in page:
        row = {"name": result["name"]}
        if task == "fanout":
            row["load_pin_count"] = result["score"]
        else:
            row["master"] = result["master"]
            if not row["master"]:
                book.missing.append("ranking.master")
            if task == "nearest":
                row["distance_um"] = result["score"] / (2 * scale)
            else:
                row.update(
                    bbox_um=[result[k] / scale for k in ("x1", "y1", "x2", "y2")],
                    bbox_area_um2=result["score"] / scale**2,
                )
        rows.append(row)
    return {kind + "s": rows}


def _stages(book, left, task):
    right = book.store.snapshot(book.query["to"])
    if (
        left["snapshot_id"] == right["snapshot_id"]
        or left["stage"] == right["stage"]
        or any(
            not left.get(k) or left[k] != right.get(k)
            for k in ("design_id", "revision_id", "run_id")
        )
    ):
        raise ValueError(
            "stage comparison requires distinct stages of the same design, revision and run"
        )
    for label, snap in (("from", left), ("to", right)):
        _cite(
            book,
            snap,
            label,
            ("instances", "location") if task == "movement" else ("instances",),
            basis="exact native instance name, to minus from",
        )
    if task == "turnover":
        diff = instance_changes(
            book.store, left["snapshot_id"], right["snapshot_id"], {"limit": "1"}
        )
        if diff["status"] != "available":
            book.missing.append("turnover.unambiguous_complete_inventory")
            return {}
        return dict(
            from_count=diff["coverage"][0]["indexed_instance_count"],
            to_count=diff["coverage"][1]["indexed_instance_count"],
            common_count=diff["matched_known_master_count"],
            added_count=diff["added_indexed_count"],
            removed_count=diff["removed_indexed_count"],
            master_changed_count=diff["master_changed_count"],
        )
    result = {}
    for label, snap in (("from", left), ("to", right)):
        obj, geo = _placed(book, snap, book.query["name"])
        if _display_name(obj["name"]) != _display_name(book.query["name"]) or any(
            type(v) is not int for v in geo["location_dbu"]
        ):
            book.missing.append(label + ".exact_name_and_location")
            return {}
        result[label + "_master"] = obj["attributes"].get("master")
        result[label + "_origin_um"] = geo["location_um"]
        book.proof[label].update(object_id=obj["object_id"], native_name=obj["name"])
    dx, dy = [b - a for a, b in zip(result["from_origin_um"], result["to_origin_um"])]
    return dict(result, dx_um=dx, dy_um=dy, manhattan_displacement_um=abs(dx) + abs(dy))


def _inputs(book, snap, label):
    ctx = snap["run_summary"]["timing_context"]
    paths = [*ctx.get("libraries", []), ctx.get("constraints")]
    paths.extend(
        ctx[k]
        for k in ("rc_script", "global_routing_segments", "parasitics")
        if ctx.get(k)
    )
    refs = [
        r
        for r in snap["source_artifacts"]
        if r.get("logical_path") in paths or r.get("category") == "raw_design_database"
    ]
    if (
        len(paths) < 2
        or not all(paths)
        or len(refs) != len(paths) + 1
        or any(sum(r.get("logical_path") == path for r in refs) != 1 for path in paths)
        or sum(r["category"] == "raw_design_database" for r in refs) != 1
    ):
        book.missing.append(label + ".timing_inputs")
    conditions = {
        k: ctx.get(k)
        for k in (
            "libraries",
            "constraints",
            "rc_script",
            "parasitics",
            "global_routing_segments",
            "ideal_clocks",
            "parasitic_mode",
            "analysis",
            "corner",
            "executor",
            "clocks",
        )
    }
    book.cite(
        snap, label, refs, conditions=conditions, filters=ctx.get("requested_filters")
    )
    return conditions, sorted((r["logical_path"], r["sha256"]) for r in refs)


def _directed(book, base):
    # The ordinary sample is never allowed to satisfy a directed request.
    if "timing" not in book.query:
        book.missing.append("directed.needs_endpoint_analysis")
        return {}
    snap = book.store.snapshot(book.query["timing"])
    target = book.query["endpoint"]
    ctx = snap.get("run_summary", {}).get("timing_context", {})
    previous = base.get("run_summary", {}).get("timing_context", {})
    if (
        not previous
        or previous.get("requested_filters")
        or previous.get("parent_snapshot_id")
        or ctx.get("requested_filters") != {"to_pin": target}
        or ctx.get("parent_snapshot_id") != base["snapshot_id"]
        or any(
            not base.get(k) or base[k] != snap.get(k)
            for k in ("stage", "revision_id", "design_id", "run_id")
        )
        or snap.get("coverage", {}).get("timing") != "parsed"
        or _inputs(book, base, "original") != _inputs(book, snap, "analysis")
        or book.missing
    ):
        book.missing.append("directed.original_context")
        return {}
    check = book.query["check"]
    matches = book.ranked(snap, check)
    if not matches["paths"] or book.missing:
        return {}
    path = matches["paths"][0]
    return {
        **{
            k: path[k]
            for k in ("startpoint", "endpoint", "slack_ns", "arrival_ns", "required_ns")
        },
        "domain": "directed report_checks paths",
        "matching": matches["matching"],
    }


def _timing(book, snap, task):
    matches = book.ranked(snap, book.query.get("check", "setup"))
    if not matches["paths"] or book.missing:
        return {}
    if task in ("peak_load", "path_review") and matches["matching"] != 1:
        book.missing.append(task + ".unique_path")
        return {}
    physical = book.store.snapshot(book.query.get("physical", snap["snapshot_id"]))
    digest = book.database_identity(snap, physical)
    path = matches["paths"][0]
    sid = physical["snapshot_id"]
    _cite(
        book,
        physical,
        "physical",
        ("pins", "instances", "location")
        if task == "path_map"
        else ("pins", "nets", "driver_loads"),
        database_sha256=digest,
    )
    if snap.get("coverage", {}).get("timing") != "parsed":
        book.missing.append("timing.coverage")
    answer = dict(domain="stored sample only", matching=matches["matching"])
    if task == "path_map":
        answer.update({k: path[k] for k in ("startpoint", "endpoint", "slack_ns")})
        answer["endpoints"] = []
        for role in ("startpoint", "endpoint"):
            name = path[role]
            pins = list_objects(
                book.store, sid, {"kind": "pin", "name": name, "limit": "2"}
            )
            if pins["count"] != 1:
                book.missing.append(role + ".native_pin")
                return {}
            pin = pins["objects"][0]
            item = dict(pin=name, instance="", bbox_um=None)
            if pin.get("parent_id"):
                obj, geo = _placed(book, physical, pin["parent_id"])
                item.update(
                    instance=obj["name"].replace(chr(92), ""),
                    bbox_um=geo["bbox_um_array"],
                )
            elif not pin["object_id"].startswith("bterm:"):
                book.missing.append(role + ".owning_instance")
            book.proof["physical"][role] = pin["object_id"]
            answer["endpoints"].append(item)
        return answer
    data = book.selected_points[path["path_id"]]
    if task == "path_review":
        return _review(book, snap, physical, path, data)
    peak = point_extrema(data, "source_order")["load"]
    point = peak["selected_point"]
    if (
        not point
        or not point.get("net_id")
        or not point.get("pin_id")
        or any(
            type(point.get(k)) not in (int, float) or not math.isfinite(point[k])
            for k in ("arrival_ns", "slew_ns", "load_ff")
        )
    ):
        book.missing.append("peak_load.measurements_or_mapping")
        return {}
    pin = _entity(book.store, sid, point["pin_id"], "pin")
    net = net_engineering(book.store, sid, point["net_id"], {"limit": "1"})
    actual = [
        r["object_id"]
        for r in book.store.relations_touching(sid, [point["pin_id"]])
        if r["subject_id"] == point["pin_id"] and r["predicate"] == "connected_to"
    ]
    if (
        actual != [point["net_id"]]
        or pin["name"].replace(chr(92), "") != point["pin_name"].replace(chr(92), "")
        or net.get("availability")
        or net["net"].get("fanout") != net["load_count"]
    ):
        book.missing.append("peak_load.connectivity")
        return {}
    book.cite(
        snap,
        "peak",
        point.get("evidence") or [],
        point_id=point["point_id"],
        tie_rule=peak["selection_rule"],
    )
    answer.update(
        pin=point["pin_name"],
        net=net["net"]["name"].replace(chr(92), ""),
        load_pin_count=net["load_count"],
        **{k: point[k] for k in ("load_ff", "arrival_ns", "slew_ns")},
    )
    return answer


def inspect(book, main, task):
    if book.query.get("check") == "both":
        raise ValueError("choose exactly one check for this task")
    if task == "pin_counts":
        return _members(book, main)
    if task == "receivers":
        return _receivers(book, main)
    if task in ("fanout", "largest", "nearest"):
        return _ranking(book, main, task)
    if task in ("movement", "turnover"):
        return _stages(book, main, task)
    if task in ("path_history", "net_history"):
        return _history(book, main, task)
    if task == "directed":
        return _directed(book, main)
    return _timing(book, main, task)


def _review(book, timing, physical, path, points):
    """One occurrence, one ordered data section, no implicit sibling reads."""
    sid = physical["snapshot_id"]
    _cite(
        book,
        physical,
        "footprint",
        ("instances", "location", "macro_classification"),
        basis="distinct native instance and net IDs on source_path, clocks excluded",
    )
    refs = [
        r
        for r in timing.get("source_artifacts", [])
        if r.get("category") == "raw_dbnetwork_map"
    ]
    book.cite(timing, "mapping", refs, section="source_path", point_count=len(points))
    if (
        timing.get("coverage", {}).get("dbnetwork") != "parsed"
        or len(refs) != 1
        or any(
            p.get("mapping_status") != "mapped"
            or not p.get("pin_id")
            or not p.get("net_id")
            or p.get("instance_name")
            and not p.get("instance_id")
            for p in points
        )
    ):
        book.missing.append("path_review.complete_native_mapping")
        return {}
    entities, placements = _path_objects(book.store, sid, points)
    cells = {p["instance_id"] for p in points if p.get("instance_id")}
    nets = {p["net_id"] for p in points}
    boxes = [placements.get(k, {}).get("bbox") or {} for k in cells]
    classes = [entities.get(k, {}).get("attributes", {}).get("is_macro") for k in cells]
    pins = {
        r["object_id"]: r
        for r in book.store.entities_by_ids(sid, [p["pin_id"] for p in points])
    }
    if (
        any(entities.get(k, {}).get("kind") != "instance" for k in cells)
        or any(entities.get(k, {}).get("kind") != "net" for k in nets)
        or any(v not in (0, 1) for v in classes)
        or any(
            b.get("x_min", 0) > b.get("x_max", 0)
            or b.get("y_min", 0) > b.get("y_max", 0)
            for b in boxes
            if all(type(b.get(k)) is int for k in _COORDS)
        )
        or any(type(b.get(k)) is not int for b in boxes for k in _COORDS)
    ):
        book.missing.append("path_review.physical_mapping")
        return {}
    links = {
        (r["subject_id"], r["object_id"])
        for r in book.store.relations_touching(sid, list(pins))
        if r["predicate"] == "connected_to"
    }
    for p in points:
        pin = pins.get(p["pin_id"], {})
        if (
            pin.get("kind") != "pin"
            or pin["name"].replace(chr(92), "") != p["pin_name"].replace(chr(92), "")
            or pin.get("parent_id") != p.get("instance_id")
            or (p["pin_id"], p["net_id"]) not in links
        ):
            book.missing.append("path_review.disconnected_point")
            return {}
    scale = _scale(physical)
    union = (
        [f(b[k] for b in boxes) / scale for k, f in zip(_COORDS, (min, min, max, max))]
        if boxes
        else None
    )
    peaks = book.peaks(points, "path_review")
    if book.missing:
        return {}
    answer = {
        k: path[k]
        for k in (
            "startpoint",
            "endpoint",
            "slack_ns",
            "arrival_ns",
            "required_ns",
            "cell_increment_ns",
            "wire_increment_ns",
        )
    }
    return dict(
        answer,
        domain="one stored source_path",
        instance_count=len(cells),
        net_count=len(nets),
        bbox_um=union,
        macro_count=sum(classes),
        max_slew_pin=peaks["slew"]["pin"],
        max_slew_ns=peaks["slew"]["max_value_ns"],
        max_capacitance_pin=peaks["load"]["pin"],
        max_capacitance_ff=peaks["load"]["max_value_ff"],
        largest_increment_ns=path["largest"]["increment_ns"],
        from_pin=path["largest"]["from_pin"],
        to_pin=path["largest"]["to_pin"],
    )


def _history(book, main, task):
    snaps = [main] + [
        book.store.snapshot(book.query[k]) for k in ("via", "to") if k in book.query
    ]
    if len({s["stage"] for s in snaps}) != len(snaps) or any(
        not main.get(k) or main[k] != s.get(k)
        for k in ("design_id", "revision_id", "run_id")
        for s in snaps
    ):
        raise ValueError("history requires distinct stages of one run and revision")
    rows = []
    for s in snaps:
        item = {"stage": s["stage"]}
        if task == "path_history":
            section = type(book)(book.store, book.query)
            match = section.ranked(s, book.query["check"])
            book.proof.update(
                {s["stage"] + "." + k: v for k, v in section.proof.items()}
            )
            if (
                section.missing
                or match["matching"] != 1
                or s.get("coverage", {}).get("timing") != "parsed"
            ):
                book.missing.append(s["stage"] + ".unique_complete_stored_path")
                continue
            p = match["paths"][0]
            item.update(
                {
                    k: p.get(k)
                    for k in (
                        "startpoint",
                        "endpoint",
                        "corner",
                        "group",
                        "slack_ns",
                        "arrival_ns",
                        "required_ns",
                    )
                }
            )
        else:
            row = net_engineering(
                book.store,
                s["snapshot_id"],
                book.query["name"],
                dict(limit="10", include_instances="1", instance_limit="1"),
            )
            _cite(
                book,
                s,
                s["stage"],
                ("instances", "pins", "nets", "driver_loads", "macro_classification"),
                object_id=row["net"]["object_id"],
                basis="same native net name, distinct receiving instances",
            )
            group = row["load_instances"]
            counts = {g["value"]: g["count"] for g in group["groups"]}
            if (
                row.get("availability")
                or row["driver_page"]["truncated"]
                or _display_name(row["net"]["name"])
                != _display_name(book.query["name"])
                or row["net"].get("fanout") != row["load_count"]
                or counts.get(0, 0) + counts.get(1, 0) != group["count"]
            ):
                book.missing.append(s["stage"] + ".net_or_classification")
                continue
            item.update(
                load_count=row["load_count"],
                drivers=row["driver_pins"],
                macro_count=counts.get(1, 0),
            )
        rows.append(item)
    if book.missing:
        return {}
    if task == "path_history":
        if any(
            not rows[0][k] or any(r[k] != rows[0][k] for r in rows)
            for k in ("group", "corner")
        ):
            book.missing.append("path_history.group_or_corner")
            return {}
        return dict(
            stages=rows,
            slack_change_ns=rows[-1]["slack_ns"] - rows[0]["slack_ns"],
            domain="same endpoints in stored samples, final minus first, no causal inference",
        )
    return dict(stages=rows, load_change=rows[-1]["load_count"] - rows[0]["load_count"])
