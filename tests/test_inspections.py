"""Exercise the public fact envelope, including holes outside a requested page."""

from copy import deepcopy

import pytest

from tests.test_facts import ask, pack, service  # noqa: F401


def design(sid="d", stage="place"):
    row = pack(sid)
    row["snapshot"]["stage"] = stage
    row["snapshot"]["source_artifacts"][0]["stage"] = stage
    row["coverage"] = dict.fromkeys(
        (
            "instances",
            "location",
            "pins",
            "pin_direction",
            "nets",
            "driver_loads",
            "timing",
            "dbnetwork",
        ),
        "parsed",
    )
    row["physical_context"][0].update(x=0, y=0)
    row["physical_context"].append(
        dict(object_id="c", x=9, y=0, bbox=dict(x_min=9, y_min=0, x_max=19, y_max=20))
    )
    row["entities"][2]["attributes"].update(fanout=1, driver_count=1, driver_ids=["z"])
    for k, d, t in [
        ("a", "INPUT", "SIGNAL"),
        ("z", "OUTPUT", "SIGNAL"),
        ("p", "INOUT", "POWER"),
        ("b", "INPUT", "SIGNAL"),
    ]:
        row["entities"].append(
            dict(
                object_id=k,
                parent_id="i",
                kind="pin",
                name="u/" + k.upper(),
                attributes=dict(direction=d, native_pin_signal_type=t),
            )
        )
    row["relations"] = [
        dict(
            subject_id=k,
            relation_id="join-" + k,
            object_id="n",
            predicate="connected_to",
        )
        for k in ["a", "z"]
    ]
    row["relations"].extend(
        [
            dict(subject_id="n", relation_id="role-" + k, object_id=k, predicate=role)
            for k, role in [("z", "driven_by"), ("a", "loads")]
        ]
    )
    for p, k in zip(row["timing_points"][1:], ["a", "z"]):
        p.update(pin_id=k, load=5e-15, slew=6, evidence=[{"artifact_id": "source"}])
    return row


def test_bounded_rank_checks_every_candidate(service):
    service.store.register(design())
    result = ask(service, "largest", "d", limit="1", detail="full")
    assert result["status"] == "available"
    assert result["data"]["proof"]["ranking"]["candidates"] == 2
    assert result["data"]["answer"]["instances"][0]["name"] == "u"
    near = ask(service, "nearest", "d", name="u")
    assert near["data"]["answer"]["instances"] == [
        dict(name="clock_buf", master="CLKBUF", distance_um=0.0045)
    ]
    assert ask(service, "fanout", "d")["data"]["answer"]["nets"] == [
        dict(name="signal", load_pin_count=1)
    ]
    for i in range(3):
        bad = design("bad" + str(i))
        if not i:
            bad["physical_context"].pop()
        elif i == 1:
            bad["physical_context"][1]["bbox"]["x_max"] = 1
        else:
            bad["run_summary"]["instance_count"] = 20
        service.store.register(bad)
        assert ask(service, "largest", "bad" + str(i), limit="1")["status"] == "partial"
    nonnumeric = design("no-load")
    del nonnumeric["entities"][2]["attributes"]["fanout"]
    service.store.register(nonnumeric)
    assert ask(service, "fanout", "no-load")["status"] == "partial"


def test_native_classification_includes_unconnected_pin(service):
    service.store.register(design())
    facts = ask(service, "pin_counts", "d", members='["u"]')
    assert facts["status"] == "available"
    u = facts["data"]["answer"]["instances"][0]
    assert [u[f"signal_{key}_pins"] for key in ["input", "output", "inout"]] == [
        2,
        1,
        0,
    ]
    for invalid in ('["u","u"]', "[]", "[null]", '"u"'):
        with pytest.raises(ValueError):
            ask(service, "pin_counts", "d", members=invalid)
    item = ask(service, "receivers", "d", name="signal", limit="1")
    assert item["status"] == "available", item
    assert item["data"]["answer"]["receiving_instance_count"] == 1


def test_movement_preserves_sign_and_stage_order(service):
    service.store.register(design())
    dest = design("target", "cts")
    dest["physical_context"][0].update(x=9, y=-4)
    dest["entities"][0]["attributes"]["master"] = "NEW"
    service.store.register(dest)
    for a, b, sign in [("d", "target", 1), ("target", "d", -1)]:
        item = ask(service, "movement", a, name="u", to=b)
        assert item["status"] == "available"
        answer = item["data"]["answer"]
        assert answer["dx_um"] == sign * 9 / 2000
        assert answer["dy_um"] == -sign * 4 / 2000
        assert answer["manhattan_displacement_um"] == pytest.approx(13 / 2000)
        diff = ask(service, "turnover", a, to=b)
        assert diff["data"]["answer"]["master_changed_count"] == 1
    unrelated = design("other", "cts")
    unrelated["snapshot"]["run_id"] = "other-run"
    service.store.register(unrelated)
    with pytest.raises(ValueError, match="same design"):
        ask(service, "movement", "other", name="u", to="d")


def test_occurrence_is_verified_against_native_connection(service):
    service.store.register(design())
    opts = dict(startpoint="u/A", endpoint="u/Z")
    a = ask(service, "peak_load", "d", **opts)
    assert a["status"] == "available", a
    assert a["data"]["answer"]["pin"] == "u/A"
    assert a["data"]["answer"]["arrival_ns"] == pytest.approx(0.1)
    assert (
        ask(service, "path_map", "d")["data"]["answer"]["endpoints"][0]["instance"]
        == "u"
    )
    broken = design("broken")
    broken["relations"].pop(0)
    service.store.register(broken)
    assert ask(service, "peak_load", "broken", **opts)["status"] == "partial"
    with pytest.raises(ValueError, match="one check"):
        ask(service, "path_map", "d", check="both")
    with pytest.raises(ValueError, match="same design database SHA256"):
        mismatch = design("mismatch")
        mismatch["snapshot"]["source_artifacts"][0]["sha256"] = "2" * 64
        service.store.register(mismatch)
        ask(service, "path_map", "d", physical="mismatch")


def test_directed_requires_parent_inputs_and_exact_filter(service):
    parent = design()
    refs = parent["snapshot"]["source_artifacts"]
    for path, kind in [("lib", "raw_library"), ("sdc", "raw_constraints")]:
        refs.append(dict(refs[0], logical_path=path, category=kind, artifact_id=path))
    context = dict(
        libraries=["lib"],
        constraints="sdc",
        corner="tt",
        executor="openroad",
        analysis="default",
        requested_filters={},
    )
    parent["run_summary"]["timing_context"] = context
    service.store.register(parent)
    opts = dict(endpoint="u/Z", check="setup")
    assert ask(service, "directed", "d", **opts)["status"] == "partial"
    for i, change in enumerate(
        [
            {},
            dict(requested_filters={"to_pin": "u/A"}),
            dict(requested_filters={"to_pin": "u/Z", "from_pin": "u/A"}),
            dict(parent_snapshot_id="other"),
            dict(corner="ss"),
            {},
        ]
    ):
        child = deepcopy(parent)
        child["snapshot"]["snapshot_id"] = sid = "child" + str(i)
        child["run_summary"]["timing_context"].update(
            parent_snapshot_id="d", requested_filters={"to_pin": "u/Z"}
        )
        child["run_summary"]["timing_context"].update(change)
        if i == 5:
            child["snapshot"]["source_artifacts"][-1]["sha256"] = "4" * 64
        service.store.register(child)
        row = ask(service, "directed", "d", timing=sid, **opts)
        assert row["status"] == ("partial" if i else "available"), row


def test_exact_path_and_net_history_support_three_phases(service):
    for i, stage in enumerate(("input", "cts", "route", "other")):
        row = design(stage, stage)
        row["coverage"]["macro_classification"] = "parsed"
        row["timing_paths"][0].update(
            slack=0.3 - i * 0.1,
            group="clock",
            corner="tt" if stage != "other" else "ss",
        )
        for p in row["timing_points"][1:]:
            p["mapping_status"] = "mapped"
        refs = row["snapshot"]["source_artifacts"]
        refs.append(
            dict(
                refs[0],
                category="raw_dbnetwork_map",
                artifact_id="map",
                logical_path="map.json",
            )
        )
        service.store.register(row)
    req = dict(check="setup", startpoint="u/A", endpoint="u/Z")
    path = ask(service, "path_review", "route", **req)
    assert path["status"] == "available", path["missing"]
    assert (
        path["data"]["answer"]["net_count"]
        == path["data"]["answer"]["instance_count"]
        == 1
    )
    trace = ask(
        service, "path_history", "input", via="cts", to="route", detail="full", **req
    )
    assert trace["status"] == "available"
    assert [s["stage"] for s in trace["data"]["answer"]["stages"]] == [
        "input",
        "cts",
        "route",
    ]
    assert len(trace["data"]["proof"]) == 3
    assert trace["data"]["answer"]["slack_change_ns"] == pytest.approx(-0.2)
    assert (
        ask(service, "path_history", "input", to="other", **req)["status"] == "partial"
    )
    assert (
        ask(
            service,
            "path_history",
            "input",
            to="route",
            **dict(req, endpoint="missing"),
        )["status"]
        == "partial"
    )
    with pytest.raises(ValueError):
        ask(service, "path_history", "input", to="cts", via="cts", **req)
    net = ask(service, "net_history", "route", to="input", name="signal")
    assert net["status"] == "available", net["missing"]
    assert net["data"]["answer"]["load_change"] == 0
    assert net["data"]["answer"]["stages"][0] == dict(
        stage="route", drivers=["u/Z"], load_count=1, macro_count=0
    )


def test_movement_accepts_unique_bus_spellings_but_never_collisions(service):
    plain = "core/R[12]$_DFF_"
    escaped = r"core/R\[12\]$_DFF_"
    for stage, name in (("place", escaped), ("finish", plain), ("conflict", plain)):
        sample = design(stage, stage)
        sample["entities"][0]["name"] = name
        if stage == "conflict":
            sample["entities"][1]["name"] = escaped
        service.store.register(sample)
    for spelling in (plain, escaped):
        answer = ask(
            service, "movement", "place", name=spelling, to="finish", detail="full"
        )
        assert answer["status"] == "available"
        assert answer["data"]["proof"]["from"]["native_name"] == escaped
        assert answer["data"]["proof"]["to"]["native_name"] == plain
        assert answer["data"]["answer"]["dx_um"] == 0
        with pytest.raises(ValueError, match="resolve to one instance"):
            ask(service, "movement", "place", name=spelling, to="conflict")
    pins = ask(service, "pin_counts", "place", members='["core/R[12]$_DFF_"]')
    assert pins["data"]["answer"]["instances"][0]["name"] == plain
    with pytest.raises(ValueError, match="distinct instances"):
        ask(
            service,
            "pin_counts",
            "place",
            members=r'["core/R[12]$_DFF_","core/R\\[12\\]$_DFF_"]',
        )
