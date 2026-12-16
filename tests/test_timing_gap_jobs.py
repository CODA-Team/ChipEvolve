"""Verify submission scopes, failure and native report identity without running STA."""

import hashlib
import json
from contextlib import nullcontext
from pathlib import Path

import pytest

from openroad_app_data_foundation.envelope import envelope
from openroad_app_data_foundation.facts import parse_parameters
from openroad_app_data_foundation.timing_gap_jobs import gap_result, submit_gaps
from tests.test_timing_regressions import add, design, read

pytest_plugins = ("tests.test_facts",)
PATH = "/snapshots/a/analyses/timing-gaps"


class Kernel:
    def submit(self, task, *, idempotent, idempotency_key):
        assert idempotent and idempotency_key == task["task_id"]
        assert (
            "script" not in task["inputs"]
            and task["inputs"]["report"] == "timing_pairs"
        )
        self.job = dict(task, run_id="ef", status="running")
        self.refs = [
            dict(
                run_id="ef",
                kind=r["category"],
                store_key=r["logical_path"],
                sha256=r["sha256"],
            )
            for r in task["inputs"]["input_provenance"]
        ]
        row = dict(
            type="check",
            path_type="max",
            startpoint="x",
            endpoint="u/Z",
            path_group="core",
            source_clock="src",
            target_clock="dst",
            source_clock_edge="rise",
            target_clock_edge="rise",
            source_path=[dict(pin=p, arrival=2e-12) for p in ("x", "u/Z")],
            data_arrival_time=2e-12,
            required_time=5e-12,
            slack=3e-12,
        )
        self.raw = json.dumps([[0, dict(checks=[row])], [1, None]]).encode()
        self.ref = dict(
            run_id="ef",
            artifact_id="ref",
            kind="analysis_report",
            store_key="reports/timing_pairs.json",
            metadata=dict(report="timing_pairs"),
            size_bytes=len(self.raw),
            sha256=hashlib.sha256(self.raw).hexdigest(),
        )
        return dict(run=self.job)

    def run(self, run_id):
        return self.job

    def artifacts(self, run_id):
        return self.refs + [self.ref]

    def download_artifact_to(self, run_id, artifact_id, path):
        Path(path).write_bytes(self.raw)


def setup(service, include=True):
    a, b = design("a", "place"), design("b", "cts")
    if include:
        add(b, "x", -0.3)
        add(b, "y", -0.1)
        add(b, "duplicate", -0.02)
        add(b, "duplicate", 0.2)
        add(a, "changed", 0.2)
        add(b, "changed", -0.1, target_clock_edge="fall")
    packet = read(service, a, b, coverage="negative")
    return dict(
        request_id="1" * 32, to="b", check="setup", receipt=packet["data"]["receipt"]
    )


def test_only_eligible_targets_and_local_missing_rows(service):
    kernel = Kernel()
    service.execution_client = kernel
    opts = setup(service)
    t = service._execute_analysis("a", "timing-gaps", opts)["ticket"]
    assert [r["startpoint"] for r in kernel.job["inputs"]["pairs"]] == ["x", "y"]
    assert t == submit_gaps(service.store, kernel, "a", opts)["ticket"]
    t.pop("snapshot_id")
    for state in ("running", "cancelled", "lost", "failed", "timed_out"):
        kernel.job["status"] = state
        data = service._get(PATH, t)
        assert data["missing_fields"] == ["baselines"] and "baselines" not in data
    kernel.job["status"] = "succeeded"
    packet = envelope(PATH, t, service._get(PATH, t))
    assert packet["status"] == "partial" and packet["missing"] == ["p2"]
    assert packet["tool"] == "timing_gaps" and packet["evidence"] == [kernel.ref]
    first, second = packet["data"]["baselines"]
    assert first["slack_ps"] == 3 and second["reason"] == "unresolved_pin"
    with pytest.raises(ValueError):
        service._get(PATH, t, service.store)
    with pytest.raises(ValueError):
        parse_parameters(PATH, "run_id=a&run_id=b")


@pytest.mark.parametrize(
    "fault", ["run", "report", "raw", "input", "digest", "wait", "duplicate", "labels"]
)
def test_do_not_mix_sources(service, fault):
    kernel = Kernel()
    opts = setup(service)
    t = submit_gaps(service.store, kernel, "a", opts)["ticket"]
    t.pop("snapshot_id")
    kernel.job["status"] = "succeeded"
    if fault == "run":
        t["run_id"] = "other"
    elif fault == "report":
        kernel.ref["run_id"] = "other"
    elif fault == "raw":
        kernel.raw = b"!" * len(kernel.raw)
    elif fault == "input":
        kernel.refs[0]["sha256"] = "0" * 64
    elif fault == "digest":
        t["request_sha256"] = "2" * 64
    elif fault == "wait":
        t["wait_seconds"] = "121"
    elif fault == "labels":
        kernel.job["labels"] = {}
    else:
        kernel.refs.append(kernel.ref)
    with pytest.raises(ValueError):
        gap_result(nullcontext(service.store), kernel, "a", t)


@pytest.mark.parametrize(
    "change",
    [
        {},
        dict(receipt="x"),
        dict(check="both"),
        dict(script="puts"),
        dict(request_id="bad"),
    ],
)
def test_wrong_request_or_no_gaps_never_submitted(service, change):
    opts = setup(service, include=bool(change))
    with pytest.raises(ValueError):
        submit_gaps(service.store, None, "a", dict(opts, **change))


def test_no_shared_paths_can_still_have_recoverable_gaps(service):
    a, b = design("a", "place"), design("b", "cts")
    b["timing_paths"][0].update(startpoint="x", slack=-0.1)
    packet = read(service, a, b, coverage="negative")
    assert packet["status"] == "available"
    check = packet["data"]["answer"]["checks"]["setup"]
    assert check["paired"] == 0 and check["regressions"] == []
    assert check["after"]["unmatched_negative"] == 1
    request = dict(
        receipt=packet["data"]["receipt"], to="b", check="setup", request_id="1" * 32
    )
    assert (
        submit_gaps(service.store, Kernel(), "a", request)["ticket"]["run_id"] == "ef"
    )
