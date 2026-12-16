"""Power tickets are scoped and can only recover one immutable native run."""

import hashlib
from contextlib import contextmanager, nullcontext
import json
from pathlib import Path

import pytest

from openroad_app_data_foundation.envelope import envelope
from openroad_app_data_foundation.facts import parse_parameters
from openroad_app_data_foundation.power_jobs import power_result, submit_power
from openroad_app_data_foundation.repository import DataStore
from openroad_app_data_foundation.server import Handler
from tests.test_eda_engineering import query_pair


@pytest.fixture
def store(tmp_path):
    parent, child = query_pair()
    parent["entities"][0]["attributes"]["native_id"] = "23"
    parent["run_summary"]["timing_context"] = dict(
        executor="openroad",
        libraries=["lib"],
        constraints="clock",
        parasitic_mode="placement",
    )
    for key in ("clock", "lib"):
        parent["snapshot"]["source_artifacts"].append(
            dict(
                parent["snapshot"]["source_artifacts"][0],
                artifact_id=key,
                logical_path=key,
                category="raw_input",
            )
        )
    db = DataStore(tmp_path / "snapshot.sqlite")
    db.register(parent)
    db.register(child)
    yield db
    db.close()


class Kernel:
    def __init__(self):
        self.jobs = {}
        self.run_row = {}
        self.report = (
            b"EDA_INSTANCE_POWER_BEGIN\n"
            + json.dumps(
                [dict(name="u", internal=0.6, switching=0.3, leakage=0.1, total=1)]
            ).encode()
            + b"\nEDA_INSTANCE_POWER_END\n"
        )
        self.source = dict(
            artifact_id="src",
            run_id="run-1",
            kind="analysis_report",
            metadata=dict(report="native"),
            size_bytes=len(self.report),
            sha256=hashlib.sha256(self.report).hexdigest(),
        )

    def submit(self, task, *, idempotent, idempotency_key):
        assert idempotent and idempotency_key == task["task_id"]
        if self.jobs.setdefault(idempotency_key, task) != task:
            raise ValueError("different task")
        self.run_row = dict(task, run_id="run-1", status="running")
        return dict(run=self.run_row)

    def run(self, run_id):
        return self.run_row

    def artifacts(self, run_id):
        return [self.source]

    def download_artifact_to(self, run_id, artifact_id, destination):
        assert run_id == "run-1" and artifact_id == "src"
        Path(destination).write_bytes(self.report)


def test_recovery_does_not_submit_or_invent_power(store):
    h = Handler.__new__(Handler)
    k = Kernel()
    h.store, h.auto_import, h.execution_client, h.archive_client = store, False, k, None
    args = dict(name="u", request_id="same", scene="slow_1")
    ticket = h._execute_analysis("child", "instance-power", args)["ticket"]
    assert submit_power(store, k, "child", args)["ticket"] == ticket
    assert len(k.jobs) == 1
    with pytest.raises(ValueError, match="different task"):
        submit_power(store, k, "child", dict(args, scene="other"))
    query = dict(ticket)
    sid = query.pop("snapshot_id")
    path = f"/snapshots/{sid}/analyses/instance-power"
    for status in ("running", "timed_out", "failed", "cancelled", "lost"):
        k.run_row["status"] = status
        msg = envelope(path, query, h._get(path, query))
        assert msg["status"] == "partial" and msg["missing"] == ["power_w"]
        assert (
            "power_w" not in msg["data"] and msg["data"]["execution_status"] == status
        )
    k.run_row["status"] = "succeeded"
    msg = envelope(path, query, h._get(path, query))
    assert msg["status"] == "available"
    assert msg["data"]["power_w"]["switching"] == 0.3
    assert msg["data"]["snapshot"]["snapshot_id"] == "child"
    assert msg["data"]["object_facts_source"]["snapshot"]["snapshot_id"] == "s"
    assert msg["evidence"] == [k.source]
    for patch in (
        dict(run_id="other"),
        dict(request_id="other"),
        dict(scene="other"),
        dict(request_sha256="0" * 64),
        dict(wait_seconds="121"),
        dict(name="i"),
        dict(extra="x"),
    ):
        with pytest.raises(ValueError):
            power_result(nullcontext(store), k, sid, dict(query, **patch))
    with pytest.raises(ValueError):
        power_result(nullcontext(store), k, "s", query)
    with pytest.raises(ValueError):
        parse_parameters(path, "run_id=r&run_id=r")
    k.report += b" "
    with pytest.raises(ValueError, match="registered evidence"):
        power_result(nullcontext(store), k, sid, query)
    k.run_row["labels"] = {}
    with pytest.raises(ValueError, match="original request"):
        power_result(nullcontext(store), k, sid, query)


@pytest.mark.parametrize(
    "bad",
    [
        dict(request_id=""),
        dict(request_id="a/b"),
        dict(name="i"),
        dict(name=""),
        dict(name=3),
        dict(scene=""),
        dict(scene=None),
        dict(scene="ss\x00"),
        dict(fields="unit"),
        dict(request_id=5),
    ],
)
def test_invalid_power_request_rejected_before_submission(store, bad):
    k = Kernel()
    with pytest.raises(ValueError):
        submit_power(store, k, "s", dict(dict(name="u", request_id="test"), **bad))
    assert not k.jobs


def test_legacy_pending_projection_keeps_run_and_is_partial(store, monkeypatch):
    from openroad_app_data_foundation import instance_power as module

    monkeypatch.setattr(
        module,
        "submit_native_query",
        lambda *a: dict(run=dict(run_id="run-1"), status="queued"),
    )
    handler = Handler.__new__(Handler)
    handler.store, handler.execution_client = store, Kernel()
    result = handler._execute_analysis(
        "s", "instance-power", dict(name="u", fields="power_w")
    )
    packet = envelope("/snapshots/s/analyses/instance-power", {}, result)
    assert packet["status"] == "partial"
    assert packet["missing"] == ["power_w"]
    assert packet["data"]["native_query"]["run_id"] == "run-1"


def test_no_reader_held_while_waiting(store, monkeypatch):
    k = Kernel()
    ticket = submit_power(store, k, "s", dict(name="u", request_id="job"))["ticket"]
    sid = ticket.pop("snapshot_id")
    reading = False

    @contextmanager
    def reader():
        nonlocal reading
        reading = True
        try:
            yield store
        finally:
            reading = False

    def lookup(run_id):
        assert not reading
        return dict(k.run_row, status="succeeded")

    monkeypatch.setattr(k, "run", lookup)
    assert (
        power_result(reader(), k, sid, dict(ticket, wait_seconds="10"))["unit"] == "W"
    )
    for path in (
        "/snapshots/s/analyses/instance%2Dpower",
        "/snapshots/s/analyses//instance-power",
    ):
        with pytest.raises(ValueError, match="duplicate power"):
            parse_parameters(path, "name=x&name=y")
    h = Handler.__new__(Handler)
    with pytest.raises(ValueError, match="outside read batches"):
        h._get("/snapshots/s/analyses/instance-power", ticket, store)


def test_scope_and_integrity_before_answer(store):
    k = Kernel()
    ticket = submit_power(store, k, "s", dict(name="u", request_id="test"))["ticket"]
    ticket.pop("snapshot_id")
    k.run_row["status"] = "succeeded"
    for wrong in (None, False, float("inf"), float("nan")):
        k.report = (
            b"EDA_INSTANCE_POWER_BEGIN\n"
            + json.dumps(
                [dict(name="u", internal=wrong, switching=0, leakage=0, total=0)]
            ).encode()
            + b"\nEDA_INSTANCE_POWER_END\n"
        )
        k.source.update(
            sha256=hashlib.sha256(k.report).hexdigest(), size_bytes=len(k.report)
        )
        with pytest.raises(ValueError):
            power_result(nullcontext(store), k, "s", ticket)
    k.source["run_id"] = "another"
    with pytest.raises(ValueError, match="one native power report"):
        power_result(nullcontext(store), k, "s", ticket)
    assert (
        envelope(
            "/snapshots/compare/analyses/instance-power",
            {},
            dict(snapshot_id="compare"),
        )["tool"]
        == "instance_power"
    )
