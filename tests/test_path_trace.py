"""An exact path can only be filled by the same calculation on its original inputs."""

import pytest
from openroad_app_data_foundation.timing_queries import submit_timing_query

from tests.test_facts import ask, service  # noqa: F401
from tests.test_inspections import design

PATH = dict(check="setup", startpoint="u/A", endpoint="u/Z")
PINS = dict(from_pin="u/A", to_pin="u/Z")
JOB = dict(
    **PINS,
    path_count=20,
    endpoint_path_count=1,
    request_id="f" * 32,
    requested_at="2026-12-15T10:30:08+00:00",
)


def fixture(sid, stage="place", parent=None):
    row = design(sid, stage)
    row["coverage"]["macro_classification"] = "parsed"
    row["timing_paths"][0].update(group="core", corner="tt")
    for p in row["timing_points"][1:]:
        p.update(mapping_status="mapped")
    refs = row["snapshot"]["source_artifacts"]
    for k, role in [
        ("map", "raw_dbnetwork_map"),
        ("lib", "raw_library"),
        ("clock", "raw_constraints"),
    ]:
        refs.append(dict(refs[0], category=role, artifact_id=k, logical_path=k))
    row["run_summary"]["timing_context"] = dict(
        libraries=["lib"],
        constraints="clock",
        executor="openroad",
        corner="tt",
        analysis="default",
        parasitic_mode=None,
        ideal_clocks=stage == "place",
        parent_snapshot_id=parent,
        requested_filters=PINS.copy() if parent else {},
    )
    return row


def test_three_sources_and_fail_closed_gaps(service):
    for sid, stage, parent in [
        ("a", "place", None),
        ("b", "cts", None),
        ("c", "route", None),
        ("fill", "cts", "b"),
    ]:
        row = fixture(sid, stage, parent)
        if sid == "b":
            row["timing_paths"][0]["endpoint"] = "x"
        if sid == "c":
            row["timing_paths"][0]["slack"] = -0.1
        service.store.register(row)
    args = dict(
        PATH, via="b", to="c", sections="pins,increments,peaks,footprint", detail="full"
    )
    r = ask(service, "path_trace", "a", **args)
    assert r["missing"] == ["cts.no_stored_match"] and r["data"]["answer"] == {}
    final = ask(service, "path_trace", "a", via_timing="fill", **args)
    assert final["status"] == "available", final["missing"]
    answer = final["data"]["answer"]
    assert [r["source"] for r in answer["stages"]] == ["stored", "directed", "stored"]
    assert answer["slack_change_ns"] == pytest.approx(-0.3)
    for r in answer["stages"]:
        assert r["data_pin_names"] == ["u/A", "u/Z"]
        assert (
            r["max_slew_pin"] == "u/A"
            and r["instance_count"] == 1
            and r["from_pin"] == "u/A"
        )
    assert final["data"]["proof"]["cts.analysis"]["snapshot"]["snapshot_id"] == "fill"
    for patch in (
        dict(via="c"),
        dict(check="both"),
        dict(sections="peaks,peaks"),
        dict(sections="unknown"),
    ):
        with pytest.raises(ValueError):
            ask(service, "path_trace", "a", **dict(args, **patch))
    with pytest.raises(ValueError):
        ask(service, "path_trace", "a", via_timing="fill", **PATH)


@pytest.mark.parametrize(
    "problem",
    ["clock", "pin", "parent", "hash", "stage", "net", "corner", "group", "name"],
)
def test_reject_changed_or_incomplete_supplements(service, problem):
    original = fixture("a")
    service.store.register(original)
    service.store.register(fixture("b", "route"))
    child = fixture("fill", parent="a")
    ctx = child["run_summary"]["timing_context"]
    if problem == "clock":
        ctx["ideal_clocks"] = False
    if problem == "pin":
        del ctx["requested_filters"]["from_pin"]
    if problem == "parent":
        ctx["parent_snapshot_id"] = "b"
    if problem == "hash":
        child["snapshot"]["source_artifacts"][-1]["sha256"] = "b" * 64
    if problem == "stage":
        child["snapshot"]["stage"] = "route"
    if problem == "net":
        child["timing_points"][1].pop("net_id")
    if problem == "name":
        child["timing_points"][1]["pin_name"] = "other"
    if problem == "corner":
        child["timing_paths"][0]["corner"] = "ss"
    if problem == "group":
        child["timing_paths"][0]["group"] = "other"
    service.store.register(child)
    r = ask(
        service, "path_trace", "a", **PATH, to="b", timing="fill", sections="footprint"
    )
    assert r["status"] == "partial" and r["data"]["answer"] == {}
    if problem == "net":
        timing = ask(service, "path_trace", "a", **PATH, timing="fill")
        assert timing["status"] == "available"


def test_stable_exact_timing_job(service):
    service.store.register(fixture("a"))
    calls = []

    class Kernel:
        def submit(self, task, **kwargs):
            calls.append((task, kwargs))
            return dict(run=dict(task, run_id="r"))

    def submit(q):
        return submit_timing_query(service.store, Kernel(), "a", q)

    for bad in (
        dict(request_id="bad"),
        dict(from_pin="unknown"),
        dict(requested_at="now"),
        dict(to_pin="\x00"),
        dict(path_count=10),
    ):
        with pytest.raises(ValueError):
            submit(dict(JOB, **bad))
    assert not calls
    a = submit(JOB)
    assert submit(JOB) == a
    assert calls[0] == calls[1]
    assert calls[0][1] == dict(
        idempotent=True, idempotency_key="path-" + JOB["request_id"]
    )
    assert a["snapshot_id"] == "a-query-" + JOB["request_id"]


def test_writer_contention_and_identity_before_import(monkeypatch):
    from threading import Lock
    from unittest.mock import Mock
    from openroad_app_data_foundation import timing_queries as jobs

    sid = "a-query-" + "f" * 32
    body = dict(snapshot_id=sid, parent_snapshot_id="a", wait_seconds=0)
    store, client = Mock(), Mock()
    client.run.return_value = dict(
        run_id="job",
        status="succeeded",
        project_id="eda-ai-timing-query",
        task_id=sid,
        design_id="chip",
        labels={"parent_snapshot_id": "a"},
    )
    client.artifacts.return_value = [dict(artifact_id="timing", kind="data_snapshot")]
    store.imported.return_value = False
    store.snapshots.return_value = [
        dict(snapshot_id=sid, source_artifacts=[dict(artifact_id="timing")])
    ]
    pack = dict(
        snapshot=dict(snapshot_id=sid, design_id="chip"),
        run_summary=dict(timing_context={"parent_snapshot_id": "other"}),
    )
    load = Mock(return_value=pack)
    monkeypatch.setattr(jobs, "load_run_bundle", load)
    lock = Lock()

    def run(**patch):
        return jobs.import_directed(store, client, "job", dict(body, **patch), lock)

    with lock:
        for bad in (
            dict(wait_seconds=True),
            dict(wait_seconds=-1),
            dict(extra="field"),
            dict(snapshot_id="a-query-" + "e" * 32),
            dict(parent_snapshot_id="other"),
        ):
            with pytest.raises(ValueError):
                run(**bad)
        waiting = run()
        assert waiting["import_status"] == "waiting_for_writer"
        assert waiting["status"] == "succeeded" and waiting["snapshot_ids"] == []
        load.assert_not_called()
    with pytest.raises(ValueError, match="identity changed"):
        run()
    assert not lock.locked()
    store.register_import.assert_not_called()
    pack["run_summary"]["timing_context"]["parent_snapshot_id"] = "a"
    assert run()["snapshot_ids"] == [sid]
    store.imported.return_value = True
    assert run()["snapshot_ids"] == [sid]
    store.register_import.assert_called_once_with("timing", pack)
    client.artifacts.return_value *= 2
    with pytest.raises(ValueError, match="exactly one"):
        run()


def test_no_timing_retry_for_missing_base_coverage(service):
    row = fixture("a")
    row["coverage"].pop("nets")
    row["timing_paths"][0]["endpoint"] = "different"
    service.store.register(row)
    blocked = ask(service, "path_trace", "a", sections="footprint", **PATH)
    assert blocked["missing"] == ["place.connectivity"]
    assert not blocked["data"]["answer"]
    timing = ask(service, "path_trace", "a", sections="timing", **PATH)
    assert timing["missing"] == ["place.no_stored_match"]
