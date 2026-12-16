"""Regressions from the AI data consumption audit."""

import pytest

from openroad_app_data_foundation.engineering import path_engineering, timing_overview
from openroad_app_data_foundation.envelope import envelope
from openroad_app_data_foundation.metadata import metadata_view
from openroad_app_data_foundation.queries import list_timing_paths, list_timing_points
from openroad_app_data_foundation.repository import DataStore
from tests.test_eda_engineering import sample


@pytest.fixture
def store(tmp_path):
    db = DataStore(tmp_path / "units.sqlite")
    pack = sample()
    first = pack["timing_paths"][0]
    first.update(slack=-50, unit="ps", evidence=[{"artifact_id": "max.rpt"}])
    pack["timing_paths"].append(
        {**first, "path_id": "other", "unit": "ns", "slack": -0.2}
    )
    a, b = pack["timing_points"][1:]
    a.update(
        instance_name="u", time_unit="ps", arrival=80, slew=80, load=4, load_unit="fF"
    )
    b.update(
        instance_name="u",
        time_unit="ns",
        arrival=0.12,
        slew=0.12,
        load=0.005,
        load_unit="pF",
    )
    db.register(pack)
    try:
        yield db
    finally:
        db.close()


def test_normalize_before_ranking_and_pagination(store):
    paths = list_timing_paths(store, "s", {"sort": "slack", "limit": "1"})
    assert paths["timing_paths"][0]["path_id"] == "other"
    for order in ("slew", "load", "arrival"):
        points = list_timing_points(store, "s", {"sort": order, "limit": "1"})
        assert points["timing_points"][0]["pin_name"] == "u/Z"


def test_point_and_aggregate_units_agree(store):
    report = path_engineering(store, "s", "p", {})
    assert report["data_path_increments"]["cell_increment_ns"] == pytest.approx(0.04)
    assert report["points"][0]["load_ff"] == pytest.approx(4)
    assert report["points"][1]["arrival_ns"] == pytest.approx(0.12)
    for view in (report, timing_overview(store, "s", {})):
        assert view["data_point_extrema"]["load"]["max_value_ff"] == pytest.approx(5)
        assert view["data_point_extrema"]["slew"]["max_value_ns"] == pytest.approx(0.12)
    assert store.records("s", "timing_points", record_id="in")[0]["arrival"] == 80


def test_unknown_units_fail_closed(tmp_path):
    db = DataStore(tmp_path / "bad.sqlite")
    pack = sample()
    pack["timing_points"][1].update(
        time_unit="cycles", arrival=2, load=9, load_unit="unknown"
    )
    pack["timing_points"][2].update(arrival=3e-9, load=1e-15)
    try:
        db.register(pack)
        report = path_engineering(db, "s", "p", {})
        assert report["data_path_increments"]["status"] == "partial"
        assert report["data_point_extrema"]["load"]["status"] == "partial"
        assert report["data_point_extrema"]["load"].get("max_value_ff") is None
        assert report["points"][0].get("load_ff") is None
    finally:
        db.close()


def test_filter_typo_is_explicit(store):
    for query in (list_timing_paths, timing_overview):
        with pytest.raises(ValueError, match="endpont"):
            query(store, "s", {"endpont": "u/Z"})


@pytest.mark.parametrize("check,prefix", [("setup", ""), ("both", "checks.setup.")])
def test_nested_proof_is_discoverable(store, check, prefix):
    route = "/snapshots/s/timing-overview"
    q = {
        "check": check,
        "include_path_details": "1",
        "fields": prefix + "path_details.evidence",
    }
    full = timing_overview(store, "s", q)
    public = envelope(route, q, metadata_view(full, q, route))
    assert public["tool"] == "timing_overview"
    assert public["evidence"][0]["artifact_id"] == "max.rpt"
