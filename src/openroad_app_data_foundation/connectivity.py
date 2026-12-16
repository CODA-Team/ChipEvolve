"""Read-only, name-bound OpenDB reviews with complete populations before slicing."""

from collections import defaultdict

from .inspection_index import catalog
from .inspections import _cite, _display_name, _scale
from .repository import RECORD_ID_BATCH_SIZE

_FIELDS = ("x_min", "y_min", "x_max", "y_max")
_COVERAGE = (
    "instances",
    "location",
    "pins",
    "pin_direction",
    "nets",
    "driver_loads",
    "macro_classification",
)
_COMPARABLE = (
    "bbox_um",
    "orientation",
    "signal_pin_count",
    "distinct_signal_net_count",
)


class _Incomplete(Exception):
    """A named observation lacks the evidence needed for the requested report."""


def _require(value, reason):
    if not value:
        raise _Incomplete(reason)


def _text(value):
    return isinstance(value, str) and value.strip()


def _named(store, sid, kind, name):
    rows = store.entities_named(sid, kind, name)
    _require(
        len(rows) == 1
        and _text(rows[0].get("name"))
        and _display_name(rows[0]["name"]) == _display_name(name),
        "unique_" + kind,
    )
    return rows[0]


def _objects(store, sid, ids, kind):
    rows = {obj["object_id"]: obj for obj in store.entities_by_ids(sid, list(ids))}
    _require(
        rows.keys() == ids
        and all(
            obj.get("kind") == kind and _text(obj.get("name")) for obj in rows.values()
        ),
        "complete_" + kind,
    )
    return rows


def _macro(obj):
    value = obj.get("attributes", {}).get("is_macro")
    _require(type(value) in (int, bool) and value in (0, 1), "macro_classification")
    return bool(value)


def _boxes(store, sid, ids):
    result = {}
    for row in store.physical_by_ids(sid, list(ids)):
        box = row.get("bbox") or {}
        _require(
            isinstance(box, dict)
            and all(type(box.get(k)) is int for k in _FIELDS)
            and box["x_min"] < box["x_max"]
            and box["y_min"] < box["y_max"],
            "placement",
        )
        result[row["object_id"]] = [box[k] for k in _FIELDS]
    _require(result.keys() == ids, "placement")
    return result


def _edges(store, sid, ids, side):
    # Project three short strings per edge, even for a high-fanout clock.
    connection = store.connection_for(sid)
    keys = sorted(ids)
    for offset in range(0, len(keys), RECORD_ID_BATCH_SIZE):
        batch = keys[offset : offset + RECORD_ID_BATCH_SIZE]
        marks = ",".join("?" for _ in batch)
        yield from connection.execute(
            f"""
            SELECT json_extract(payload,'$.subject_id'),json_extract(payload,'$.predicate'),
                   json_extract(payload,'$.object_id')
            FROM records WHERE snapshot_id=? AND record_type='relations'
            AND json_extract(payload,'$.{side}') IN ({marks})""",
            [sid, *batch],
        )


def _direction(pin):
    direction = pin.get("attributes", {}).get("direction")
    _require(direction in ("INPUT", "OUTPUT", "INOUT"), "pin_direction")
    return direction


def _pins(store, sid, roles):
    # Directional validation needs no pin geometry. Avoid decoding full pin
    # entities, especially the geometry arrays of high-fanout networks.
    conn = store.connection_for(sid)
    ids = sorted(roles)
    for offset in range(0, len(ids), RECORD_ID_BATCH_SIZE):
        batch = ids[offset : offset + RECORD_ID_BATCH_SIZE]
        marks = ",".join("?" for _ in batch)
        seen = 0
        for pid, owner, direction, name in conn.execute(
            f"""
             SELECT record_id,json_extract(payload,'$.parent_id'),
                    json_extract(payload,'$.attributes.direction'),json_extract(payload,'$.name')
             FROM records WHERE snapshot_id=? AND record_type='entities'
             AND record_id IN ({marks}) AND +json_extract(payload,'$.kind')='pin'""",
            [sid, *batch],
        ):
            _require(
                direction in ("INPUT", "OUTPUT", "INOUT")
                and _text(name)
                and (owner is None or _text(owner)),
                "pin_direction",
            )
            seen += 1
            yield pid, owner, direction, name
        _require(seen == len(batch), "complete_pin")


def _placements(store, sid, ids):
    conn = store.connection_for(sid)
    meta = catalog(conn, sid)
    if len(ids) > 512 and meta and meta["instances"] is not None:
        # Scan the existing compact, immutable projection once. The index is keyed
        # by name rather than native ID. Never scan it once per receiver.
        found = 0
        for oid, name, kind, x1, y1, x2, y2 in conn.execute(
            "SELECT record_id,name,is_macro,x1,y1,x2,y2 FROM main.inspection_cells_v1 WHERE snapshot_id=?",
            (sid,),
        ):
            if oid in ids:
                _require(kind in (0, 1) and _text(name), "macro_classification")
                _require(x1 < x2 and y1 < y2, "placement")
                found += 1
                yield oid, name, kind, (x1, y1, x2, y2)
        _require(found == len(ids), "complete_instance")
        return
    keys = sorted(ids)
    for offset in range(0, len(keys), RECORD_ID_BATCH_SIZE):
        group = set(keys[offset : offset + RECORD_ID_BATCH_SIZE])
        boxes = _boxes(store, sid, group)
        for oid, cell in _objects(store, sid, group, "instance").items():
            yield oid, cell["name"], _macro(cell), boxes[oid]


def _roles(store, sid, nets):
    """Check forward/reverse links, directional roles and independent declared totals."""
    roles = {}
    targets = defaultdict(set)
    for nid, role, pid in _edges(store, sid, nets, "subject_id"):
        if role in ("loads", "driven_by"):
            _require(pid not in roles, "unique_net_role")
            roles[pid] = (nid, role)
    for pid, rel, nid in _edges(store, sid, nets, "object_id"):
        if rel == "connected_to":
            _require(
                roles.get(pid, (None,))[0] == nid and pid not in targets[nid],
                "connection",
            )
            targets[nid].add(pid)
    _require(sum(map(len, targets.values())) == len(roles), "connection")
    del targets
    loads = defaultdict(int)
    drivers = defaultdict(dict)
    owners = defaultdict(set)
    for pid, parent, direction, name in _pins(store, sid, roles):
        nid, role = roles[pid]
        driver = direction == ("OUTPUT" if parent else "INPUT")
        _require(driver == (role == "driven_by"), "driver_direction")
        if driver:
            drivers[nid][pid] = name
        else:
            loads[nid] += 1
            if parent:
                owners[nid].add(parent)
    for nid, net in nets.items():
        attrs = net["attributes"]
        declared = attrs.get("driver_ids")
        _require(
            type(attrs.get("fanout")) is int
            and attrs["fanout"] == loads[nid]
            and type(attrs.get("driver_count")) is int
            and attrs["driver_count"] == len(drivers[nid])
            and isinstance(declared, list)
            and all(_text(v) for v in declared)
            and sorted(declared) == sorted(drivers[nid]),
            "driver_load_counts",
        )
    return loads, drivers, owners


def _net(store, sid, net, scale, limit):
    nid = net["object_id"]
    loads, drivers, owners = _roles(store, sid, {nid: net})
    _require(len(drivers[nid]) <= 10, "driver_list_limit")
    macros = []
    union = None
    for _, name, block, box in _placements(store, sid, owners[nid]):
        if block:
            macros.append(name)
        if union is None:
            union = list(box)
        else:
            for i, f in enumerate((min, min, max, max)):
                union[i] = f(union[i], box[i])
    macros.sort()
    if union:
        union = [v / scale for v in union]
    return dict(
        name=net["name"],
        load_count=loads[nid],
        drivers=sorted(drivers[nid].values()),
        instance_count=len(owners[nid]),
        macro_count=len(macros),
        standard_cell_count=len(owners[nid]) - len(macros),
        first_macros=macros[:limit],
        last_macros=macros[-limit:],
        bbox_um=union,
    )


def _terminals(store, sid, cell):
    oid = cell["object_id"]
    prefix = cell["name"] + "/"
    pins = {
        p["object_id"]: p for p in store.children_of(sid, oid) if p.get("kind") == "pin"
    }
    members = {
        pin
        for pin, rel, _ in _edges(store, sid, {oid}, "object_id")
        if rel == "belongs_to"
    }
    _require(pins and members == pins.keys(), "pin_inventory")
    links = defaultdict(dict)
    for edge in store.relations_touching(sid, list(pins)):
        pin, rel, target = edge["subject_id"], edge["predicate"], edge["object_id"]
        if rel in ("loads", "driven_by"):
            if target in pins:
                expected = (
                    "driven_by" if _direction(pins[target]) == "OUTPUT" else "loads"
                )
                _require(rel == expected, "driver_direction")
            pin, target, rel = target, pin, "role"
        if pin in pins and rel in ("role", "belongs_to", "connected_to"):
            _require(rel not in links[pin], "duplicate_pin_link")
            links[pin][rel] = target
    terminals = {}
    ids = set()
    for pid, pin in pins.items():
        name = pin.get("name")
        _require(
            _text(name)
            and name.startswith(prefix)
            and name != prefix
            and links[pid].get("belongs_to") == oid,
            "pin_identity",
        )
        local = name[len(prefix) :]
        signal_type = pin.get("attributes", {}).get("native_pin_signal_type")
        _require(_text(signal_type) and local not in terminals, "pin_classification")
        nid = links[pid].get("connected_to")
        _require(nid == links[pid].get("role"), "connection")
        if nid:
            ids.add(nid)
        terminals[local] = (signal_type, _direction(pin), nid)
    nets = _objects(store, sid, ids, "net")
    _require(
        all(_text(n.get("attributes", {}).get("signal_type")) for n in nets.values()),
        "net_type",
    )
    return terminals, nets


def _cell(store, sid, cell, scale, limit, macro_only):
    term, nets = _terminals(store, sid, cell)
    props = cell["attributes"]
    block = _macro(cell)
    _require(not macro_only or block, "expected_macro")
    _require(
        _text(props.get("master")) and _text(props.get("orientation")),
        "master_or_orientation",
    )
    oid = cell["object_id"]
    box = _boxes(store, sid, {oid})[oid]
    signal = {k: v for k, v in term.items() if v[0] == "SIGNAL"}
    inputs = sorted(
        k for k, (_, direction, _) in signal.items() if direction == "INPUT"
    )
    outputs = {n for _, direction, n in signal.values() if direction == "OUTPUT" and n}
    loads, _, owners = _roles(store, sid, {n: nets[n] for n in outputs})
    ordered = sorted(outputs, key=lambda n: (-loads[n], nets[n]["name"]))
    top = ordered[:limit]
    selected = {oid for n in top for oid in owners[n]}
    macro_ids = {oid for oid, _, block, _ in _placements(store, sid, selected) if block}
    return dict(
        name=cell["name"],
        master=props["master"],
        orientation=props["orientation"],
        is_macro=block,
        bbox_um=[v / scale for v in box],
        signal_pin_count=len(signal),
        distinct_signal_net_count=len({n for _, _, n in signal.values() if n}),
        input_pin_count=len(inputs),
        output_net_count=len(outputs),
        unconnected_signal_pin_count=sum(n is None for _, _, n in signal.values()),
        pins=[
            dict(pin=k, net=nets[n]["name"] if (n := signal[k][2]) else None)
            for k in inputs[:limit]
        ],
        nets=[
            dict(
                name=nets[n]["name"],
                load_count=loads[n],
                receiving_macro_count=len(owners[n] & macro_ids),
            )
            for n in top
        ],
    )


def _pair(store, sid, cells, scale, limit):
    a, b = [c["object_id"] for c in cells]
    _require(a != b, "distinct_instances")
    left, right = [_terminals(store, sid, c)[1] for c in cells]
    names = sorted(
        left[n]["name"]
        for n in left.keys() & right.keys()
        if left[n]["attributes"]["signal_type"] == "SIGNAL"
    )
    boxes = _boxes(store, sid, {a, b})
    distance = sum(
        abs(boxes[a][i] + boxes[a][i + 2] - boxes[b][i] - boxes[b][i + 2])
        for i in (0, 1)
    ) / (2 * scale)
    return dict(
        name=cells[0]["name"],
        with_instance=cells[1]["name"],
        distance_um=distance,
        shared_net_count=len(names),
        first_shared_nets=names[:limit],
    )


def review(book, main, task):
    q = book.query
    snaps = [main] + [book.store.snapshot(q[k]) for k in ("via", "to") if k in q]
    if (
        "via" in q
        and "to" not in q
        or len({s["stage"] for s in snaps}) != len(snaps)
        or any(
            not s.get("stage") or not s.get(k) or s[k] != main.get(k)
            for s in snaps
            for k in ("design_id", "revision_id", "run_id")
        )
    ):
        raise ValueError("expected distinct stages of one design, revision and run")
    limit = int(q.get("limit", "3"))
    rows = []
    for snap in snaps:
        stage = snap["stage"]
        sid = snap["snapshot_id"]
        _cite(
            book,
            snap,
            "links." + stage,
            _COVERAGE,
            basis="native OpenDB names, SIGNAL terminals, distinct receiving owners, ports excluded from owners, INOUT loads",
            order="native names ascending, output nets by decreasing load count first",
            limit=limit,
        )
        if book.missing:
            return {}
        try:
            kind = "net" if task == "net_links" else "instance"
            cells = [
                _named(book.store, sid, kind, q[k])
                for k in ("name", "with_instance")
                if k in q
            ]
            if rows:
                for cell, key in zip(cells, ("name", "with_instance")):
                    _require(cell["name"] == rows[0][key], "same_native_name")
            book.proof["links." + stage]["object_ids"] = [c["object_id"] for c in cells]
            args = (
                book.store,
                sid,
                cells if task == "shared_links" else cells[0],
                _scale(snap),
                limit,
            )
            if task == "shared_links":
                row = _pair(*args)
            elif task == "net_links":
                row = _net(*args)
            else:
                row = _cell(*args, macro_only=task == "macro_links")
            rows.append(dict(stage=stage, **row))
        except _Incomplete as exc:
            book.missing.append(stage + "." + str(exc))
            return {}
    if len(rows) == 1:
        return rows[0]
    result = dict(stages=rows)
    if task == "net_links":
        result["load_change"] = rows[-1]["load_count"] - rows[0]["load_count"]
    if task in ("instance_links", "macro_links"):
        result.update(
            unchanged=all(
                r[key] == rows[0][key] for r in rows[1:] for key in _COMPARABLE
            ),
            compared_fields=list(_COMPARABLE),
        )
    return result
