"""Submit a bounded STA query using only artifacts attached to its snapshot."""

import time
from .bundle import load_run_bundle
from eda_toolkits.jobs import timing_task, validate_timing_query
from .timing_facts import timing_fact_snapshot


def submit_timing_query(store, client, snapshot_id, query):
    validate_timing_query(query)
    snapshot = store.snapshot(snapshot_id)
    facts = timing_fact_snapshot(store, snapshot)
    task = timing_task(snapshot, query, facts_snapshot_id=facts["snapshot_id"])
    inputs = task["inputs"]
    result = client.submit(task)["run"]
    return {
        "run": result,
        "snapshot_id": inputs["snapshot_id"],
        "parent_snapshot_id": snapshot_id,
    }


def timing_query_status(store, client, run_id, wait_seconds=0, *, import_results=True):
    status, design_id, artifact_ids = timing_query_execution(client, run_id, wait_seconds)
    for artifact_id in artifact_ids:
        if import_results and not store.imported(artifact_id):
            store.register_import(artifact_id, load_run_bundle(client, run_id, artifact_id))
    status['snapshot_ids'] = timing_query_snapshots(store, design_id, artifact_ids)
    return status


def timing_query_execution(client, run_id, wait_seconds):
    run = wait_query_run(client, run_id, wait_seconds)
    if run["project_id"] != "eda-ai-timing-query":
        raise KeyError("run is not a timing query")
    design_id, artifact_ids = None, []
    if run["status"] == "succeeded":
        artifact_ids = [artifact['artifact_id'] for artifact in client.artifacts(run_id)
                        if artifact['kind'] == 'data_snapshot']
        if artifact_ids:
            design_id = run['design_id']
    return {
        "run_id": run_id,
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
