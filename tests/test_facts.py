"""Acceptance of compact answers, full receipts and fail-closed coverage."""

import hashlib
import json

import pytest
from openroad_app_data_foundation.batch_reads import read_batch
from openroad_app_data_foundation.envelope import envelope
from openroad_app_data_foundation.facts import parse_parameters
from openroad_app_data_foundation.repository import DataStore
from openroad_app_data_foundation.server import Handler
from tests.test_eda_engineering import sample


def pack(sid="s", ws=0.2, clock=1):
    bundle = sample()
    snap = bundle["snapshot"]
    source = {
        "artifact_id": "source",
        "run_id": "run",
        "stage": "finish",
        "size_bytes": 5,
        "category": "raw_design_database",
        "logical_path": "final.odb",
        "sha256": "a" * 64,
    }
    snap.update(snapshot_id=sid, source_artifacts=[source])
    bundle["run_summary"].update(instance_count=2, net_count=1)
    bundle["entities"][1]["attributes"]["is_macro"] = 0
    refs = [{"artifact_id": "source"}]
    bundle["timing_paths"][0].update(
        unit="ns", slack=ws, data_arrival_time=0.8, required_time=1, evidence=refs
    )
    for i, p in enumerate(bundle["timing_points"]):
        p.update(time_unit="ps", arrival=100 * i, instance_name="u")
    bundle["observations"] = [
        {
            "observation_id": "metric:finish__" + key,
            "kind": "metric",
            "value": val,
            "evidence": refs,
            "context": {"evaluation_conditions": {"period": clock}},
        }
        for key, val in {
            "flow__platform__time_units": "1ns",
            "timing__setup__ws": ws,
            "corner:ss__timing__hold__ws": -0.01,
            "corner:ff__timing__hold__ws": -0.02,
            "corner:ff__timing__hold__wns": -0.03,
        }.items()
    ]
    return bundle


@pytest.fixture
def service(tmp_path):
    db = DataStore(tmp_path / "facts.sqlite")
    try:
        db.register(pack())
        handler = Handler.__new__(Handler)
        handler.store = db
        yield handler
    finally:
        db.close()


def ask(handler, task, sid="s", **selectors):
    q = {"task": task, **selectors}
    path = "/snapshots/" + sid + "/facts"
    return envelope(path, q, handler._get(path, q))


def test_receipt_covers_answer_selection_and_proof(service):
    compact = ask(service, "metrics", names="WS,WNS")
    full = ask(service, "metrics", names="WS,WNS", detail="full")
    assert compact["status"] == "available"
    assert compact["data"]["answer"] == {
        "WS": {"value": 0.2, "unit": "ns"},
        "WNS": {"value": 0, "unit": "ns"},
    }
    assert "proof" not in compact["data"]
    packet = full["data"].copy()
    receipt = packet.pop("receipt")
    assert (
        receipt
        == compact["data"]["receipt"]
        == hashlib.sha256(
            json.dumps(
                packet, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode()
        ).hexdigest()
    )
    assert packet["proof"]["WNS"]["raw_value"] == 0.2
    assert packet["proof"]["WNS"]["sources"][0]["sha256"] == "a" * 64
    assert receipt != ask(service, "metrics", names="WS")["data"]["receipt"]


def test_corners_and_partial_metrics(service):
    assert ask(service, "metrics", names="HOLD_WNS")["missing"] == [
        "HOLD_WNS.ambiguous"
    ]
    for corner, value in [("ss", -0.01), ("ff", -0.03)]:
        r = ask(service, "metrics", names="HOLD_WNS", corner=corner)
        assert r["data"]["answer"]["HOLD_WNS"]["value"] == value
    result = ask(service, "metrics", names="WS,AREA")
    assert result["status"] == "partial" and result["missing"] == ["AREA.absent"]


def test_missing_or_invalid_proof_is_a_gap(service):
    bundle = pack("b")
    bundle["observations"][1]["evidence"] = []
    service.store.register(bundle)
    assert ask(service, "metrics", "b", names="WS")["missing"] == ["WS.verified_source"]


@pytest.mark.parametrize(
    "q",
    [
        {"task": "critical", "endpont": "u"},
        {"task": "metrics", "names": "WNZ"},
        {"task": "critical", "limit": "0"},
        {"task": "critical", "limit": "11"},
        {"task": "changes"},
        {"task": "critical", "endpoint": ""},
        {"task": "metrics", "names": "WS,WS"},
        {"task": "inventory", "detail": "other"},
        {"task": "analyze"},
    ],
)
def test_reject_unapplied_parameters(service, q):
    with pytest.raises(ValueError):
        service._get("/snapshots/s/facts", q)


def test_ordered_batch_and_repeated_selector(service):
    req = "/snapshots/s/facts?task=critical"
    with pytest.raises(ValueError):
        parse_parameters(req.split("?")[0], "task=critical&check=setup&check=hold")
    results = read_batch(
        {"requests": [req, req + "&task=net", req + "&endpoint="]}, service._get
    )
    assert [r["status"] for r in results["results"]] == [
        "available",
        "unavailable",
        "unavailable",
    ]


def test_sample_not_exhaustive_and_empty_never_proves_absence(service):
    result = ask(service, "critical", check="both")
    assert result["status"] == "partial" and result["missing"] == [
        "hold.no_stored_match"
    ]
    setup = result["data"]["answer"]["setup"]
    assert setup["matching"] == 1 and "sample" in setup["domain"]
    assert setup["paths"][0]["cell_increment_ns"] == pytest.approx(0.1)
    assert ask(service, "critical", endpoint="absent")["status"] == "partial"


def test_bad_ranking_beyond_top_one_and_broken_point_sequence(service):
    bundle = pack("b")
    bundle["timing_paths"].append(
        dict(bundle["timing_paths"][0], path_id="worse", unit="cycles")
    )
    service.store.register(bundle)
    result = ask(service, "critical", "b")
    assert result["missing"] == ["setup.unrankable_slack"]
    assert not result["data"]["answer"]["setup"]["paths"]
    bundle = pack("c")
    bundle["timing_points"][2].update(ordinal=1)
    service.store.register(bundle)
    assert ask(service, "critical", "c")["missing"] == ["setup.p.point_sequence"]


def test_comparison_orientation_coverage_and_units(service):
    bundle = pack("b", ws=-0.1)
    bundle["entities"][0]["attributes"]["master"] = "NEW"
    service.store.register(bundle)
    service.store.register(pack("c", clock=2))
    answer = ask(service, "compare", names="WS", to="b")["data"]["answer"]
    assert answer["candidate_minus_baseline"]["WS"] == pytest.approx(-0.3)
    invalid = ask(service, "compare", names="WS", to="c")
    assert (
        invalid["status"] == "partial"
        and invalid["data"]["answer"]["candidate_minus_baseline"] == {}
    )
    changes = ask(service, "changes", to="b")
    assert (
        changes["status"] == "available"
        and changes["data"]["answer"]["master_changed_count"] == 1
    )
    assert ask(service, "inventory")["data"]["answer"]["indexed"]["net_count"] == 1
    with pytest.raises(ValueError):
        ask(service, "changes", to="s")


def test_summary_requires_run_revision_and_database(service):
    for i, prop in enumerate(["design_id", "revision_id", "run_id", "digest"]):
        bundle = pack(str(i))
        if prop == "digest":
            bundle["snapshot"]["source_artifacts"][0]["sha256"] = "c" * 64
        else:
            bundle["snapshot"][prop] = "other"
        service.store.register(bundle)
        with pytest.raises(ValueError):
            ask(service, "summary", timing="s", physical=str(i), names="WS")
    assert (
        ask(service, "summary", timing="s", physical="s", names="WS")["status"]
        == "available"
    )


def test_incomplete_object_counts_are_not_negative_evidence(service):
    assert ask(service, "net", name="signal")["status"] == "partial"
    assert ask(service, "instance", name="u")["status"] == "partial"
    bundle = pack("b")
    bundle["run_summary"]["instance_count"] = 22
    service.store.register(bundle)
    assert ask(service, "inventory", "b")["status"] == "partial"
    assert ask(service, "changes", to="b")["status"] == "partial"


def test_conflicting_unit_declarations_cannot_win_by_row_order(service):
    bundle = pack("b")
    bundle["observations"].append(
        {
            "observation_id": "metric:run__flow__platform__time_units",
            "kind": "metric",
            "value": "1ps",
        }
    )
    service.store.register(bundle)
    assert ask(service, "metrics", "b", names="WS")["status"] == "partial"


def test_bad_fresh_selector_fails_before_execution(service, monkeypatch):
    from openroad_app_data_foundation import resolved_timing

    monkeypatch.setattr(
        resolved_timing,
        "submit_timing_query",
        lambda *args: pytest.fail("submitted work"),
    )
    service.execution_client = object()
    with pytest.raises(ValueError, match="endpont"):
        service._execute_analysis("s", "timing-overview", {"endpont": "A"})


def test_compare_shares_repeated_conditions_within_the_proof(service):
    service.store.register(pack("b"))
    result = ask(service, "compare", names="WS,WNS", to="b", detail="full")
    proof = result["data"]["proof"]
    assert proof["baseline.WS"]["evaluation_conditions"] == {"period": 1}
    assert proof["candidate.WNS"]["same_conditions_as"] == "baseline.WS"
    assert "evaluation_conditions" not in proof["candidate.WNS"]


def test_profile_uses_reported_data_points_and_declared_units(service):
    bundle = pack("b")
    for point in bundle["timing_points"]:
        point.update(slew=12, load=0.02, load_unit="pF")
    service.store.register(bundle)
    result = ask(service, "profile", "b")
    assert result["status"] == "available"
    peaks = result["data"]["answer"]["setup"]["paths"][0]["reported_peaks"]
    assert peaks["slew"]["max_value_ns"] == pytest.approx(0.012)
    assert peaks["load"]["max_value_ff"] == pytest.approx(20)
    for point in bundle["timing_points"]:
        point.update(load_unit="unknown")
    bundle["snapshot"]["snapshot_id"] = "c"
    service.store.register(bundle)
    assert "setup.p.load" in ask(service, "profile", "c")["missing"]


def test_review_checks_both_database_bindings_and_retains_independent_paths(service):
    args = dict(
        to="b", timing="s", physical="s", to_timing="b", to_physical="b", names="WS"
    )
    other = pack("b", ws=-0.1)
    other["snapshot"]["run_id"] = "new"
    other["snapshot"]["source_artifacts"][0]["run_id"] = "new"
    other["timing_paths"][0]["endpoint"] = "different/D"
    service.store.register(other)
    result = ask(service, "review", detail="full", **args)
    assert result["status"] == "available"
    answer = result["data"]["answer"]
    assert answer["metrics"]["candidate_minus_baseline"]["WS"] == pytest.approx(-0.3)
    assert answer["sampled_minima"]["setup"]["endpoint_name_changed"]
    for side in ("baseline", "candidate"):
        assert result["data"]["proof"][side + ".setup.p"]
    with pytest.raises(ValueError, match="same design, revision and run"):
        ask(service, "review", **dict(args, to_timing="s"))
    with pytest.raises(ValueError, match="two runs"):
        ask(service, "review", **dict(args, to="s"))


def test_pair_requires_distinct_objects_and_coverage(service):
    with pytest.raises(ValueError, match="distinct"):
        ask(service, "pair", name="u", with_instance="i")
    result = ask(service, "pair", name="u", with_instance="clock_buf")
    assert result["status"] == "partial"
    assert (
        "pair.bbox" in result["missing"]
        and "pair.connectivity_coverage" in result["missing"]
    )
