"""Recoverable OpenDB block coordinates of one connected macro ITerm."""

import math
import re

from eda_toolkits.inputs import snapshot_inputs
from eda_toolkits.jobs import native_task
from eda_toolkits.openroad.pins import parse_pin_geometry, pin_geometry_script

from .discovery import list_objects
from .identity import snapshot_identity
from .native_jobs import bind_request, recover_job, submit_job
from .timing_facts import fact_source


def _object(store, sid, kind, oid):
    (obj,) = list_objects(store, sid, {"kind": kind, "ids": oid})["objects"]
    if obj["object_id"] != oid or obj["kind"] != kind:
        raise ValueError("native object mismatch")
    return obj


def _request(store, sid, args):
    if set(args) != {"request_id", "name", "object_id"} or not all(
        isinstance(v, str) for v in args.values()
    ):
        raise ValueError("expected request_id, exact macro pin name and object_id")
    key, name, oid = args["request_id"], args["name"], args["object_id"]
    if (
        not re.fullmatch("[A-Za-z0-9_-]{1,64}", key)
        or not re.fullmatch("iterm:[1-9][0-9]*", oid)
        or not name.strip()
        or len(name.encode()) > 4096
        or any(ord(c) < 32 for c in name)
    ):
        raise ValueError("invalid macro pin request")
    snapshot = store.snapshot(sid)
    scale = snapshot["run_summary"].get("dbu_per_micron")
    source = fact_source(snapshot)
    if (
        type(scale) not in (int, float)
        or not math.isfinite(scale)
        or scale <= 0
        or len(source["database"]) != 1
        or not isinstance(source["database"][0].get("sha256"), str)
        or not re.fullmatch("[0-9a-f]{64}", source["database"][0]["sha256"])
    ):
        raise ValueError("expected one original database and positive DBU per micron")
    pin = _object(store, sid, "pin", oid)
    attr = pin["attributes"]
    parent_id = pin.get("parent_id")
    net = attr.get("net_name")
    if (
        pin["name"] != name
        or attr.get("native_id") != oid.split(":")[1]
        or not isinstance(parent_id, str)
        or not re.fullmatch("inst:[1-9][0-9]*", parent_id)
        or not isinstance(net, str)
        or not net.strip()
        or not attr.get("net_id")
    ):
        raise ValueError("expected a connected original ITerm with this name")
    parent = _object(store, sid, "instance", parent_id)
    attrs = parent["attributes"]
    orientation = attrs.get("orientation")
    if (
        attrs.get("native_id") != parent_id.split(":")[1]
        or type(attrs.get("is_macro")) not in (int, bool)
        or attrs["is_macro"] != 1
        or not parent["name"]
        or parent["name"] != name.rpartition("/")[0]
        or not name.rpartition("/")[2]
        or orientation
        not in ("R0", "R90", "R180", "R270", "MX", "MY", "MXR90", "MYR90")
    ):
        raise ValueError("expected a macro parent with an original orientation")
    inputs, staged = snapshot_inputs(snapshot, False)
    _, _, script = pin_geometry_script("iterm", attr["native_id"])
    task = native_task(snapshot, inputs, staged, script)
    task["task_id"] = "pin-engineering-" + key
    scope = dict(
        snapshot=snapshot_identity(snapshot),
        object_facts_source=source,
        pin=dict(
            object_id=oid,
            name=name,
            parent_id=parent_id,
            dbu_per_micron=scale,
            orientation=orientation,
            net=net,
            position_basis="OpenDB dbITerm.getAvgXY",
        ),
    )
    return bind_request(task, scope, "pin")


def submit_pin(store, client, snapshot_id, args):
    task, _ = _request(store, snapshot_id, args)
    return submit_job(client, snapshot_id, args, task, "pin")


def pin_result(reader, client, snapshot_id, query):
    result, report = recover_job(
        reader, client, snapshot_id, query, _request, "pin", "position_um"
    )
    if report is None:
        return result
    text, ref = report
    if any(
        sum(line.startswith(tag) for line in text.splitlines()) != 1
        for tag in ("EDA_PIN_POSITION", "EDA_PIN_BBOX")
    ):
        raise ValueError("expected one native pin position and box")
    coords, _ = parse_pin_geometry(text)
    if coords is None:
        return dict(
            result,
            resolution_status="partial",
            missing_fields=["position_um"],
            position_success=False,
            evidence=[ref],
        )
    scale = result["pin"]["dbu_per_micron"]
    return dict(
        result,
        position_success=True,
        position_dbu=coords,
        position_um=[v / scale for v in coords],
        evidence=[ref],
    )
