"""Submit a fixed power calculation once and recover it by run and request ID."""

import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from eda_toolkits.inputs import snapshot_inputs
from eda_toolkits.jobs import native_task
from eda_toolkits.openroad.power import parse_instance_power

from .identity import snapshot_identity
from .instance_power import resolve_power
from .timing_facts import fact_source
from .timing_queries import wait_query_run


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
    digest = hashlib.sha256(
        json.dumps(
            [scope, task], sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    task["labels"]["power_request_sha256"] = digest
    return task, scope


def _check(run, task, run_id):
    if (
        not run_id
        or run.get("run_id") != run_id
        or any(run.get(k) != task[k] for k in ("task_id", "project_id", "design_id"))
        or any((run.get("labels") or {}).get(k) != v for k, v in task["labels"].items())
    ):
        raise ValueError("power run does not match the original request")


def submit_power(store, client, snapshot_id, args):
    task, _ = _request(store, snapshot_id, args)
    run = client.submit(task, idempotent=True, idempotency_key=task["task_id"])["run"]
    _check(run, task, run.get("run_id"))
    return dict(
        snapshot_id=snapshot_id,
        ticket=dict(
            snapshot_id=snapshot_id,
            **args,
            run_id=run["run_id"],
            request_sha256=task["labels"]["power_request_sha256"],
        ),
    )


def power_result(reader, client, snapshot_id, query):
    args = dict(query)
    run_id = args.pop("run_id", "")
    digest = args.pop("request_sha256", "")
    wait = args.pop("wait_seconds", "0")
    if (
        not re.fullmatch(r"[0-9]{1,3}", wait)
        or int(wait) > 120
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", run_id)
    ):
        raise ValueError("expected power run ID and wait_seconds in 0..120")
    # Do not hold a bounded database connection while EF queues, computes or
    # streams the report. The request digest pins this read to the original job.
    with reader as store:
        task, scope = _request(store, snapshot_id, args)
    if digest != task["labels"]["power_request_sha256"]:
        raise ValueError("power calculation binding changed")
    run = client.run(run_id)
    _check(run, task, run_id)
    if int(wait) and run["status"] not in (
        "succeeded",
        "failed",
        "timed_out",
        "cancelled",
        "lost",
    ):
        run = wait_query_run(client, run_id, int(wait))
        _check(run, task, run_id)
    result = dict(
        snapshot_id=snapshot_id,
        **scope,
        run_id=run_id,
        request_id=args["request_id"],
        request_sha256=digest,
        execution_status=run["status"],
    )
    if run["status"] != "succeeded":
        return dict(
            result,
            resolution_status="partial",
            missing_fields=["power_w"],
            terminal_reason=run.get("terminal_reason"),
        )
    sources = [
        a
        for a in client.artifacts(run_id)
        if a["kind"] == "analysis_report"
        and (a.get("metadata") or {}).get("report") == "native"
    ]
    if len(sources) != 1 or sources[0].get("run_id") != run_id:
        raise ValueError("expected one native power report for this run")
    ref = sources[0]
    if (
        not isinstance(ref.get("artifact_id"), str)
        or not ref["artifact_id"].strip()
        or type(ref.get("size_bytes")) is not int
        or ref["size_bytes"] <= 0
        or not isinstance(ref.get("sha256"), str)
    ):
        raise ValueError("missing native report identity")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "native.rpt"
        client.download_artifact_to(run_id, ref["artifact_id"], str(path))
        raw = path.read_bytes()
    if (
        len(raw) != ref["size_bytes"]
        or hashlib.sha256(raw).hexdigest() != ref["sha256"]
    ):
        raise ValueError("power report bytes differ from registered evidence")
    report = parse_instance_power(raw.decode("utf-8"), args["name"], run_id)

    # STA may escape bus indices and generated names in its JSON output.
    # Do not silently discard unrelated backslashes from a different name.
    def normalized(name):
        return re.sub(r"\\(?=[\[\]$])", "", name)

    if normalized(report["name"]) != normalized(args["name"]):
        raise ValueError("native power instance name mismatch")
    return dict(
        result,
        unit="W",
        power_w={k: report[k] for k in ("internal", "switching", "leakage", "total")},
        evidence=[ref],
    )
