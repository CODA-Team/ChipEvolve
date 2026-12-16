"""Submit a bounded STA query using only artifacts attached to its snapshot."""

import re
import time
from datetime import datetime, timezone

from eda_toolkits.jobs import timing_task, validate_timing_query

from .bundle import load_run_bundle
from .timing_facts import timing_fact_snapshot


def submit_timing_query(store, client, snapshot_id, query):
    options = dict(query)
    stable = "request_id" in options or "requested_at" in options
    keywords = {}
    submit = {}
    if stable:
        key = options.pop("request_id", None)
        created = options.pop("requested_at", None)
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
            raise ValueError("expected a 32-hex request ID")
        if not isinstance(created, str) or datetime.fromisoformat(created).tzinfo != timezone.utc:
            raise ValueError("expected UTC requested_at with +00:00")
        if set(options) != {"from_pin", "to_pin", "path_count", "endpoint_path_count"} or (
            options["path_count"] != 20 or options["endpoint_path_count"] != 1
        ):
            raise ValueError("expected one exact path request with fixed report limits")
        keywords = dict(analysis_id=key, created_at=created)
        submit = dict(idempotent=True, idempotency_key="path-" + key)
    validate_timing_query(options)
    snapshot = store.snapshot(snapshot_id)
    facts = timing_fact_snapshot(store, snapshot)
    if stable:
        ctx = snapshot.get("run_summary", {}).get("timing_context") or {}
        if (facts["snapshot_id"] != snapshot_id or ctx.get("requested_filters")
                or ctx.get("parent_snapshot_id") or not ctx.get("libraries")):
            raise ValueError("explicit path analysis requires the unfiltered base snapshot")
        for name in (options["from_pin"], options["to_pin"]):
            if (not name.strip() or any(ord(c) < 32 for c in name)
                    or len(store.entities_named(snapshot_id, "pin", name)) != 1):
                raise ValueError("expected one original pin or port at each end")
    task = timing_task(snapshot, options, facts_snapshot_id=facts["snapshot_id"], **keywords)
    inputs = task["inputs"]
    result = client.submit(task, **submit)["run"]
    if stable and (not result.get("run_id") or any(result.get(k) != task[k] for k in
                   ("task_id", "design_id", "project_id")) or
                   (result.get("labels") or {}).get("parent_snapshot_id") != snapshot_id):
        raise ValueError("timing submission identity changed")
    return {
        "run": result,
        "snapshot_id": inputs["snapshot_id"],
        "parent_snapshot_id": snapshot_id,
    }


def import_directed(store, client, run_id, body, writer):
    """Keep a busy bulk import from turning an explicit analysis into an HTTP timeout."""
    if set(body) != {"snapshot_id", "parent_snapshot_id", "wait_seconds"}:
        raise ValueError("expected exact job binding and a writer wait budget")
    wait = body["wait_seconds"]
    parent, sid = body["parent_snapshot_id"], body["snapshot_id"]
    if (type(wait) is not int or not 0 <= wait <= 120 or not isinstance(parent, str)
            or not parent or not isinstance(sid, str)
            or not re.fullmatch(re.escape(parent) + "-query-[a-f0-9]{32}", sid)):
        raise ValueError("invalid directed timing job or writer wait budget")
    status, design, artifacts = timing_query_execution(client, run_id, 0)
    if (status["task_id"] != sid or status["parent_snapshot_id"] != parent
            or status["status"] != "succeeded" or len(artifacts) != 1):
        raise ValueError("expected exactly one successful result from this analysis")
    if not writer.acquire(timeout=wait):
        return dict(status, import_status="waiting_for_writer")
    try:
        artifact = artifacts[0]
        if not store.imported(artifact):
            pack = load_run_bundle(client, run_id, artifact)
            snap = pack["snapshot"]
            context = pack["run_summary"].get("timing_context") or {}
            if (snap["snapshot_id"] != sid or snap["design_id"] != design
                    or context.get("parent_snapshot_id") != parent):
                raise ValueError("timing result identity changed before import")
            store.register_import(artifact, pack)
        status["snapshot_ids"] = timing_query_snapshots(store, design, artifacts)
        if status["snapshot_ids"] != [sid]:
            raise ValueError("unexpected imported timing snapshot")
        return status
    finally:
        writer.release()


def timing_query_status(store, client, run_id, wait_seconds=0, *, import_results=True):
    status, design_id, artifact_ids = timing_query_execution(client, run_id, wait_seconds)
    for artifact_id in artifact_ids:
        if import_results and not store.imported(artifact_id):
            store.register_import(artifact_id, load_run_bundle(client, run_id, artifact_id))
    status['snapshot_ids'] = timing_query_snapshots(store, design_id, artifact_ids)
    return status


def timing_query_execution(client, run_id, wait_seconds):
    run = wait_query_run(client, run_id, wait_seconds)
    if run.get("run_id", run_id) != run_id or run["project_id"] != "eda-ai-timing-query":
        raise KeyError("run is not a timing query")
    design_id, artifact_ids = None, []
    if run["status"] == "succeeded":
        artifact_ids = [artifact['artifact_id'] for artifact in client.artifacts(run_id)
                        if artifact['kind'] == 'data_snapshot']
        if artifact_ids:
            design_id = run['design_id']
    return {
        "run_id": run_id,
        "task_id": run.get("task_id"),
        "parent_snapshot_id": (run.get("labels") or {}).get("parent_snapshot_id"),
        "status": run["status"],
        "snapshot_ids": [],
        "terminal_reason": run.get("terminal_reason"),
    }, design_id, artifact_ids


def timing_query_snapshots(store, design_id, artifact_ids):
    if not artifact_ids:
        return []
    # The status view reports snapshots attached to the last result artifact.
    return [s['snapshot_id'] for s in store.snapshots(design_id=design_id)
            if any(ref.get('artifact_id') == artifact_ids[-1] for ref in s['source_artifacts'])]


def wait_query_run(client, run_id, wait_seconds):
    if not 0 <= wait_seconds <= 120:
        raise ValueError("wait_seconds must be between 0 and 120")
    deadline = time.monotonic() + wait_seconds
    run = client.run(run_id)
    while run["status"] not in (
        "succeeded",
        "failed",
        "timed_out",
        "cancelled",
        "lost",
    ):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(1, remaining))
        run = client.run(run_id)
    return run
