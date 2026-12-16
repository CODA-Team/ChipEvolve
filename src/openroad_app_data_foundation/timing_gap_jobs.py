"""Reproduce a stored comparison and recover only eligible missing baselines."""

import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from eda_toolkits.jobs import timing_pairs_task
from eda_toolkits.openroad.timing_batch import MAX_PAIRS, parse_batch

from .facts import _digest, facts
from .timing_queries import wait_query_run


def _request(store, sid, args):
    if (
        set(args) != {"to", "check", "receipt", "request_id"}
        or any(not isinstance(v, str) or not v.strip() for v in args.values())
        or args["check"] not in ("both", "setup", "hold")
        or not re.fullmatch("[a-f0-9]{32}", args["request_id"])
    ):
        raise ValueError("expected timing comparison selectors, receipt and request ID")
    packet = facts(
        store,
        sid,
        dict(
            task="timing_regressions",
            to=args["to"],
            check=args["check"],
            coverage="negative",
            detail="full",
        ),
    )
    if packet["missing_fields"] or packet["receipt"] != args["receipt"]:
        raise ValueError("incomplete or changed timing comparison")
    proof = packet["proof"]
    context = proof["before.inputs"]["conditions"]
    gaps = proof["after.sample"]["negative_gaps"]
    targets = [
        row
        for check in ("setup", "hold")
        for row in gaps.get(check, [])
        if row["reason"] == "absent_endpoints"
        and all(context.get(k) == row[k] for k in ("analysis", "corner"))
    ]
    if not 1 <= len(targets) <= MAX_PAIRS:
        raise ValueError(f"expected 1..{MAX_PAIRS} eligible timing pairs")
    task = timing_pairs_task(store.snapshot(sid), targets, args["request_id"])
    task["labels"]["timing_request_sha256"] = _digest([args, task])
    return packet["scope"], task, targets


def _check(run, task, run_id):
    if (
        not run_id
        or run.get("run_id") != run_id
        or any(run.get(k) != task[k] for k in ("task_id", "design_id", "project_id"))
        or any((run.get("labels") or {}).get(k) != v for k, v in task["labels"].items())
    ):
        raise ValueError("timing run does not match submitted request")


def submit_gaps(store, client, sid, args):
    scope, task, _ = _request(store, sid, args)
    run = client.submit(task, idempotent=True, idempotency_key=task["task_id"])["run"]
    _check(run, task, run.get("run_id"))
    ticket = dict(
        args,
        snapshot_id=sid,
        run_id=run["run_id"],
        request_sha256=task["labels"]["timing_request_sha256"],
    )
    return dict(scope=scope, snapshot_id=sid, ticket=ticket)


def _report(client, task, run_id):
    artifacts = client.artifacts(run_id)
    for source in task["inputs"]["input_provenance"]:
        matches = [a for a in artifacts if a.get("store_key") == source["logical_path"]]
        if (
            len(matches) != 1
            or matches[0].get("run_id") != run_id
            or matches[0].get("sha256") != source["sha256"]
        ):
            raise ValueError("timing input differs from original snapshot")
    reports = [a for a in artifacts if a["kind"] == "analysis_report"]
    if len(reports) != 1:
        raise ValueError("expected one directed timing report")
    ref = reports[0]
    if (
        ref.get("run_id") != run_id
        or ref.get("store_key") != "reports/timing_pairs.json"
        or (ref.get("metadata") or {}).get("report") != "timing_pairs"
        or not isinstance(ref.get("artifact_id"), str)
        or not ref["artifact_id"].strip()
        or type(ref.get("size_bytes")) is not int
        or not 0 < ref["size_bytes"] <= 128 * 1024**2
    ):
        raise ValueError("invalid timing report identity or size")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "report.json"
        client.download_artifact_to(run_id, ref["artifact_id"], str(path))
        raw = path.read_bytes()
    if len(raw) != ref["size_bytes"] or hashlib.sha256(raw).hexdigest() != ref.get(
        "sha256"
    ):
        raise ValueError("timing report bytes differ from registered evidence")
    return ref, raw


def gap_result(reader, client, sid, query):
    args = dict(query)
    run_id = args.pop("run_id", "")
    digest = args.pop("request_sha256", "")
    wait = args.pop("wait_seconds", "0")
    if (
        not re.fullmatch("[A-Za-z0-9_-]{1,128}", run_id)
        or not re.fullmatch("[0-9]{1,3}", wait)
        or int(wait) > 120
    ):
        raise ValueError("expected timing run ID and wait_seconds in 0..120")
    with reader as store:
        scope, task, targets = _request(store, sid, args)
    if digest != task["labels"]["timing_request_sha256"]:
        raise ValueError("timing calculation binding changed")
    run = client.run(run_id)
    _check(run, task, run_id)
    if int(wait) and run["status"] not in (
        "succeeded",
        "failed",
        "timed_out",
        "lost",
        "cancelled",
    ):
        run = wait_query_run(client, run_id, int(wait))
        _check(run, task, run_id)
    result = dict(
        args,
        scope=scope,
        snapshot_id=sid,
        run_id=run_id,
        request_sha256=digest,
        execution_status=run["status"],
    )
    if run["status"] != "succeeded":
        return dict(
            result,
            resolution_status="partial",
            missing_fields=["baselines"],
            terminal_reason=run.get("terminal_reason"),
        )
    ref, raw = _report(client, task, run_id)
    readings = parse_batch(raw, targets)
    rows = [dict(r, path_id=t["path_id"]) for r, t in zip(readings, targets)]
    unresolved = [r["path_id"] for r in rows if "reason" in r]
    if unresolved:
        result.update(resolution_status="partial", missing_fields=unresolved)
    return dict(result, baselines=rows, evidence=[ref])
