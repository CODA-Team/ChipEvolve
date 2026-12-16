"""Submit a fixed power calculation once and recover it by run and request ID."""

import re

from eda_toolkits.inputs import snapshot_inputs
from eda_toolkits.jobs import native_task
from eda_toolkits.openroad.power import parse_instance_power

from .identity import snapshot_identity
from .instance_power import resolve_power
from .timing_facts import fact_source
from .native_jobs import bind_request, recover_job, submit_job


def _request(store, snapshot_id, args):
    if not {"request_id", "name"} <= args.keys() or set(args) - {
        "request_id",
        "name",
        "scene",
    }:
        raise ValueError("expected request_id, exact instance name and optional scene")
    key = args["request_id"]
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
        raise ValueError("invalid power request ID")
    name = args["name"]
    if not isinstance(name, str) or not name.strip() or len(name.encode()) > 4096:
        raise ValueError("invalid instance name")
    if any(ord(c) < 32 for c in name) or (
        "scene" in args
        and (
            not isinstance(args["scene"], str)
            or any(ord(c) < 32 for c in args["scene"])
        )
    ):
        raise ValueError("invalid native name or scene")
    snapshot = store.snapshot(snapshot_id)
    facts, instance, script = resolve_power(
        store, snapshot, name, args.get("scene"), exact=True
    )
    inputs, staged = snapshot_inputs(facts, True)
    source = fact_source(facts)
    if len(source["database"]) != 1 or not inputs.get("liberty_paths"):
        raise ValueError("power requires one original database and original libraries")
    task = native_task(facts, inputs, staged, script)
    task["task_id"] = "instance-power-" + key
    # Bind the complete original timing inputs, script, requested snapshot and
    # object. The execution service rejects reuse of a key for a different task.
    scope = dict(
        snapshot=snapshot_identity(snapshot),
        object_facts_source=source,
        instance=dict(name=name, object_id=instance["object_id"]),
        scene=args.get("scene"),
    )
    return bind_request(task, scope, "power")


def submit_power(store, client, snapshot_id, args):
    task, _ = _request(store, snapshot_id, args)
    return submit_job(client, snapshot_id, args, task, "power")


def power_result(reader, client, snapshot_id, query):
    result, report_bytes = recover_job(
        reader, client, snapshot_id, query, _request, "power", "power_w"
    )
    if report_bytes is None:
        return result
    text, ref = report_bytes
    name = result["instance"]["name"]
    report = parse_instance_power(text, name, result["run_id"])

    # STA may escape bus indices and generated names in its JSON output.
    # Do not silently discard unrelated backslashes from a different name.
    def normalized(name):
        return re.sub(r"\\(?=[\[\]$])", "", name)

    if normalized(report["name"]) != normalized(name):
        raise ValueError("native power instance name mismatch")
    return dict(
        result,
        unit="W",
        power_w={k: report[k] for k in ("internal", "switching", "leakage", "total")},
        evidence=[ref],
    )
