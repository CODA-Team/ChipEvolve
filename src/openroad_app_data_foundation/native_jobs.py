"""Shared receipt binding and immutable native report recovery for fixed jobs."""

import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .timing_queries import wait_query_run


def bind_request(task, scope, kind):
    digest = hashlib.sha256(
        json.dumps(
            [scope, task], sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    task["labels"][kind + "_request_sha256"] = digest
    return task, scope


def _check(run, task, run_id):
    if (
        not run_id
        or run.get("run_id") != run_id
        or any(run.get(k) != task[k] for k in ("task_id", "project_id", "design_id"))
        or any((run.get("labels") or {}).get(k) != v for k, v in task["labels"].items())
    ):
        raise ValueError("native run does not match the original request")


def submit_job(client, snapshot_id, args, task, kind):
    run = client.submit(task, idempotent=True, idempotency_key=task["task_id"])["run"]
    _check(run, task, run.get("run_id"))
    return dict(
        snapshot_id=snapshot_id,
        ticket=dict(
            snapshot_id=snapshot_id,
            **args,
            run_id=run["run_id"],
            request_sha256=task["labels"][kind + "_request_sha256"],
        ),
    )


def recover_job(reader, client, snapshot_id, query, build, kind, missing):
    args = dict(query)
    run_id = args.pop("run_id", "")
    digest = args.pop("request_sha256", "")
    wait = args.pop("wait_seconds", "0")
    if (
        not re.fullmatch(r"[0-9]{1,3}", wait)
        or int(wait) > 120
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", run_id)
    ):
        raise ValueError("expected native run ID and wait_seconds in 0..120")
    # Do not hold a bounded database connection while EF queues, computes or
    # streams the report. The request digest pins this read to the original job.
    with reader as store:
        task, scope = build(store, snapshot_id, args)
    if digest != task["labels"][kind + "_request_sha256"]:
        raise ValueError("native calculation binding changed")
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
            missing_fields=[missing],
            terminal_reason=run.get("terminal_reason"),
        ), None
    return result, _verified_report(client, run_id, kind)


def _verified_report(client, run_id, kind):
    sources = [
        a
        for a in client.artifacts(run_id)
        if a["kind"] == "analysis_report"
        and (a.get("metadata") or {}).get("report") == "native"
    ]
    if len(sources) != 1 or sources[0].get("run_id") != run_id:
        raise ValueError(f"expected one native {kind} report for this run")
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
        raise ValueError("native report bytes differ from registered evidence")
    return raw.decode("utf-8"), ref
