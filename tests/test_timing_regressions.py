"""A pair is not a rank. Unpaired samples and changed conditions stay visible."""

from copy import deepcopy

import pytest

from tests.test_facts import ask
from tests.test_path_trace import fixture

pytest_plugins = ("tests.test_facts",)


def design(sid, stage, check="setup", parent=None):
    row = fixture(sid, stage, parent)
    refs = row["snapshot"]["source_artifacts"]
    refs.append(
        dict(
            refs[0],
            category="raw_timing_report",
            artifact_id="timing",
            logical_path="report.json",
        )
    )
    p = row["timing_paths"][0]
    p.update(
        check=check,
        analysis="default",
        path_type="max" if check == "setup" else "min",
        source_clock="src",
        target_clock="dst",
        source_clock_edge="rise",
        target_clock_edge="rise",
        point_ids=["clock", "in", "out"],
        evidence=[dict(artifact_id="timing", detail=dict(path_index=0))],
    )
    for point in row["timing_points"][1:]:
        point.update(evidence=deepcopy(p["evidence"]))
    return row


def add(row, name, slack, **attrs):
    i = len(row["timing_paths"])
    path = deepcopy(row["timing_paths"][0])
    path.update(path_id="p" + str(i), startpoint=name, slack=slack, **attrs)
    path["evidence"][0]["detail"]["path_index"] = i
    path["point_ids"] = []
    for original in row["timing_points"][:3]:
        p = deepcopy(original)
        p.update(
            point_id=p["point_id"] + str(i),
            path_id=path["path_id"],
            evidence=deepcopy(path["evidence"]),
        )
        if p.get("pin_name") == "u/A":
            p["pin_name"] = name
        path["point_ids"].append(p["point_id"])
        row["timing_points"].append(p)
    row["timing_paths"].append(path)


def read(service, left, right, **options):
    service.store.register(left)
    service.store.register(right)
    query = dict(check="setup", to="b", detail="full")
    return ask(service, "timing_regressions", "a", **dict(query, **options))


def test_pairing_and_negative_gaps(service):
    a, b = design("a", "place"), design("b", "cts")
    b["timing_paths"][0].update(
        slack=50, unit="ps", required_time=890, data_arrival_time=840
    )
    b["timing_points"][-1].update(arrival=220)
    for row in (a, b):
        add(row, "duplicate", 0.01, unit="ns")
        add(
            row,
            "edge",
            0.01,
            unit="ns",
            source_clock_edge="rise" if row == a else "fall",
        )
        add(row, "new", 0.01 if row == a else -0.01, unit="ns")
        add(row, "equal", 0.1 if row == a else 100, unit="ns" if row == a else "ps")
    add(a, "duplicate", 0.02)
    add(b, "extra", -400)
    result = read(service, a, b)
    assert result["status"] == "available", result["missing"]
    packet = result["data"]
    r = packet["answer"]["checks"]["setup"]
    assert r["paired"] == 3 and r["unchanged"] == 1 and r["worsened"] == 2
    assert r["before"]["unpaired"] == dict(
        absent_endpoints=0, different_context=1, ambiguous=2
    )
    assert r["after"]["unpaired"] == dict(
        absent_endpoints=1, different_context=1, ambiguous=1
    )
    assert r["after"]["negative"] == 2 and r["after"]["unmatched_negative"] == 1
    assert not r["same_worst_pair"] and not r["after"]["worst"]["paired"]
    (gap,) = packet["proof"]["after.sample"]["negative_gaps"]["setup"]
    assert gap["startpoint"] == "extra" and gap["reason"] == "absent_endpoints"
    assert r["newly_negative"] == 1 and r["worst_new_negative"]["startpoint"] == "new"
    (winner,) = r["regressions"]
    assert winner["delta_ps"] == dict(
        slack=-150,
        arrival=40,
        required=-110,
        cell=20,
        wire=0,
        first=0,
        arrival_residual=20,
        slack_residual=0,
    )
    assert winner["most_adverse_segment"]["increment_change_ps"] == 20
    assert packet["answer"]["changed_conditions"] == ["ideal_clocks"]
    reverse = ask(service, "timing_regressions", "b", to="a", check="setup")["data"][
        "answer"
    ]["checks"]["setup"]
    assert reverse["improved"] == 2 and not reverse["regressions"]
    assert ask(service, "timing_regressions", "a", to="b")["status"] == "partial"
    assert (
        ask(service, "timing_regressions", "a", to="b", check="setup")["data"][
            "receipt"
        ]
        == packet["receipt"]
    )


def test_hold_sign_and_source_sequence(service):
    a, b = design("a", "place", "hold"), design("b", "cts", "hold")
    b["timing_paths"][0].update(slack=0.14, data_arrival_time=0.78, required_time=1.039)
    b["timing_points"][-1]["arrival"] = 180
    result = read(service, a, b, check="hold")
    item = result["data"]["answer"]["checks"]["hold"]["regressions"][0]
    assert item["delta_ps"]["slack_residual"] == -1
    assert item["most_adverse_segment"]["increment_change_ps"] == -20
    assert item["shared_segments"] == 1 and item["same_pin_sequence"]


def test_changed_route_no_matching_segment(service):
    a, b = design("a", "place"), design("b", "cts")
    b["timing_paths"][0].update(slack=-0.01, point_ids=["clock", "in", "mid", "out"])
    b["timing_points"][-1]["ordinal"] = 3
    b["timing_points"].append(
        dict(
            b["timing_points"][-1],
            ordinal=2,
            point_id="mid",
            instance_name="v",
            pin_name="v/Z",
            arrival=130,
        )
    )
    r = read(service, a, b)["data"]["answer"]["checks"]["setup"]
    target = r["worst_new_negative"]
    assert r["same_worst_pair"] and target["shared_segments"] == 0
    assert not target["same_pin_sequence"] and target["most_adverse_segment"] is None
    assert target["delta_ps"]["wire"] == 100 and target["delta_ps"]["cell"] == -100


@pytest.mark.parametrize(
    "problem",
    [
        "report",
        "out_of_scope",
        "count",
        "missing",
        "unit",
        "unknown",
        "incomplete",
        "sequence",
        "reference",
        "section",
        "duplicate",
        "corner",
        "context",
        "overflow",
    ],
)
def test_fail_closed(service, problem):
    a, b = design("a", "place"), design("b", "cts")
    p = b["timing_paths"][0]
    p["slack"] = -0.1
    if problem == "unit":
        add(a, "unrankable", 0.5, unit="hr")
    elif problem == "overflow":
        p.update(slack=-1e308, unit="s")
    elif problem == "unknown":
        p.pop("analysis")
    elif problem == "missing":
        p["source_clock_edge"] = "fall"
    elif problem == "out_of_scope":
        b["run_summary"]["timing_context"]["parent_snapshot_id"] = "other"
    elif problem == "sequence":
        p["point_ids"].reverse()
    elif problem == "incomplete":
        b["timing_points"][-1]["time_unit"] = "?"
    elif problem == "context":
        b["coverage"]["timing"] = "empty"
    elif problem == "count":
        b["run_summary"]["timing_path_count"] = 12
    elif problem == "reference":
        b["timing_points"][-1]["evidence"][0]["detail"]["path_index"] = 2
    elif problem == "section":
        b["timing_points"][-1]["evidence"][0]["detail"]["section_index"] = 0
    elif problem == "corner":
        p["corner"] = "ss"
    elif problem == "duplicate":
        add(b, "u/A", -0.2)
    elif problem == "report":
        p["evidence"] = [dict(artifact_id="source")]
    r = read(service, a, b)
    assert r["status"] == "partial" and not r["data"]["answer"]
    if problem in ("duplicate", "missing"):
        assert r["missing"] == ["timing_regressions.setup.no_unique_pairs"]


def test_reject_cross_run_and_unrelated_selectors(service):
    a, b = design("a", "place"), design("b", "cts")
    b["snapshot"]["run_id"] = "other"
    with pytest.raises(ValueError, match="same design"):
        read(service, a, b)
    for arg in (
        dict(via="c"),
        dict(limit="11"),
        dict(check="max"),
        dict(startpoint="x"),
    ):
        with pytest.raises(ValueError):
            ask(service, "timing_regressions", "a", to="b", **arg)
