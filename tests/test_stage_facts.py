"""Public envelope regressions for stage summaries, checks and native coverage."""

import pytest
from tests.test_facts import ask, service  # noqa: F401
from tests.test_inspections import design


def bundle(sid="d", stage="place"):
    b = design(sid, stage)
    b["coverage"]["macro_classification"] = "parsed"
    b["entities"][0]["attributes"]["is_macro"] = 1
    sources = b["snapshot"]["source_artifacts"]
    for kind, key in [("raw_constraints", "sdc"), ("raw_timing_report", "sta")]:
        sources.append(
            dict(
                sources[0],
                artifact_id=key,
                logical_path=key,
                category=kind,
                sha256=key[-1] * 64,
            )
        )
    clocks = [
        dict(name="v", period=2000, period_ui=123, unit="ps", virtual=True),
        dict(name="c", period=1e-9, unit="s", virtual=0),
    ]
    b["run_summary"].update(
        core_bbox=dict(x_min=0, y_min=0, x_max=100, y_max=100),
        timing_path_count=3,
        timing_context=dict(
            constraints="sdc",
            clocks=clocks,
            requested_filters={},
            parent_snapshot_id=None,
        ),
    )
    p = b["timing_paths"][0]
    p.update(
        path_type="max",
        slack=-0.1,
        evidence=[{"artifact_id": "sta", "sha256": "a" * 64}],
    )
    b["timing_paths"].extend(
        [
            dict(
                p,
                path_id="a",
                unit="ps",
                slack=-100,
                startpoint="a/b[0]",
                group="asynchronous",
            ),
            dict(p, path_id="b", path_type="min", slack=0, check="hold"),
        ]
    )
    return b


def test_full_and_selected(service):
    service.store.register(bundle())
    r = ask(
        service,
        "stage_facts",
        "d",
        sections="inventory,core,clocks,max,min",
        detail="full",
    )
    assert r["status"] == "available", r["missing"]
    a = r["data"]["answer"]
    assert a["macro_count"] == a["standard_cell_count"] == 1
    assert a["macro_area_percent"] == 2
    assert a["core_bbox_um"] == [0, 0, 0.05, 0.05]
    assert a["clocks"] == [
        dict(name="c", period_ns=1, virtual=False),
        dict(name="v", period_ns=2, virtual=True),
    ]
    assert a["max"] == dict(startpoint="a/b[0]", endpoint="u/Z", slack_ns=-0.1)
    assert r["data"]["proof"]["worst.max"]["candidates"] == 2
    assert a["min"]["slack_ns"] == 0
    for sections in ("max,max", "core,extra", "setup"):
        with pytest.raises(ValueError):
            ask(service, "stage_facts", "d", sections=sections)
    assert ask(
        service,
        "measure",
        "d",
        measures="min_period_ns=1,max_period_ns<=2,virtual_clock_count>0,physical_clock_count>0,macro_area_percent>1.9",
    )["data"]["answer"]["all_match"]
    assert not ask(
        service, "measure", "d", measures="min_slack_ns>0,max_slack_ns>=-0.1"
    )["data"]["answer"]["all_match"]


@pytest.mark.parametrize(
    "error",
    [
        "clock_unit",
        "missing_source",
        "duplicate",
        "count",
        "filtered",
        "parent",
        "bad_path",
        "mixed",
        "unknown",
        "empty",
        "geometry",
        "bad_population",
        "corrupt_evidence",
    ],
)
def test_incomplete_is_local_to_requested_sections(service, error):
    row = bundle()
    summary = row["run_summary"]
    context = summary["timing_context"]
    clocks = context["clocks"]
    test = "max"
    if error == "count":
        summary["timing_path_count"] = 4
    elif error == "filtered":
        context["requested_filters"] = {"group": "clk"}
    elif error == "parent":
        context["parent_snapshot_id"] = "s"
    elif error == "bad_path":
        del row["timing_paths"][0]["endpoint"]
    elif error == "mixed":
        row["timing_paths"][0]["time_unit"] = "ps"
    elif error == "unknown":
        row["timing_paths"][0]["path_type"] = "?"
    elif error == "corrupt_evidence":
        row["timing_paths"][0]["evidence"] = [
            {"artifact_id": "source", "sha256": "a" * 64}
        ]
    elif error == "geometry":
        test = "core"
        row["physical_context"][0]["bbox"]["x_max"] = 0
    elif error == "bad_population":
        test = "core"
        summary["instance_count"] = 99
    else:
        test = "clocks"
        if error == "clock_unit":
            clocks[0]["unit"] = "?"
        elif error == "missing_source":
            context["constraints"] = "missing"
        elif error == "duplicate":
            clocks[1]["name"] = "v"
        else:
            clocks.clear()
    service.store.register(row)
    good = "clocks" if test != "clocks" else "min"
    assert ask(service, "stage_facts", "d", sections=good)["status"] == "available"
    r = ask(service, "stage_facts", "d", sections=test + "," + good)
    assert r["status"] == "partial" and not r["data"]["answer"]


def test_ordered_comparison(service):
    a = bundle()
    b = bundle("b", "cts")
    for p in b["timing_paths"][:2]:
        p.update(slack=0.2, unit="ns")
    service.store.register(a)
    service.store.register(b)
    terms = "delta_max_slack_ns>=0.3,delta_net_count<=0,delta_macro_area_percent=0,min_period_ns=1"
    r = ask(service, "measure", "d", to="b", measures=terms, detail="full")["data"]
    assert r["answer"]["all_match"]
    assert r["answer"]["operands"]["max_slack_ns"] == {"from": -0.1, "to": 0.2}
    assert set(r["proof"]) >= {
        "origin.worst.max",
        "target.worst.max",
        "target.clocks",
        "population",
        "origin.population",
    }
    assert not ask(service, "measure", "b", to="d", measures=terms)["data"]["answer"][
        "all_match"
    ]
    other = bundle("other", "cts")
    other["snapshot"]["revision_id"] = "other"
    service.store.register(other)
    for options in (
        dict(to="other", measures=terms),
        dict(to="d", measures=terms),
        dict(measures=terms),
        dict(to="b", measures="min_period_ns"),
        dict(to="b", measures="delta_net_count>=-1.2"),
        dict(measures="physical_clock_count=-1"),
    ):
        with pytest.raises(ValueError):
            ask(service, "measure", "d", **options)


def test_region_intersection_and_identity(service):
    service.store.register(bundle())
    for left, expected in (("0.005", []), ("0.004999", ["u"])):
        a = ask(service, "region_macros", "d", bbox_um=f"[{left},0,1,1]")["data"][
            "answer"
        ]
        assert a["macro_names"] == expected and a["macro_count"] == len(expected)
    bad = bundle("bad")
    bad["entities"][0]["name"] = " "
    service.store.register(bad)
    assert (
        ask(service, "region_macros", "bad", bbox_um="[0,0,1,1]")["status"] == "partial"
    )


def test_bounded_lists_and_sub_dbu_edges(service):
    row = bundle()
    service.store.register(row)
    result = ask(service, "region_macros", "d", bbox_um="[0.004999999999999999,0,1,1]")
    assert result["data"]["answer"]["macro_names"] == ["u"]
    large = bundle("large")
    for i in range(256):
        key = f"macro{i}"
        large["entities"].append(dict(large["entities"][0], object_id=key, name=key))
        large["physical_context"].append(
            dict(large["physical_context"][0], object_id=key)
        )
    large["run_summary"]["instance_count"] += 256
    service.store.register(large)
    assert (
        ask(service, "region_counts", "large", bbox_um="[0,0,1,1]")["data"]["answer"][
            "macro_count"
        ]
        == 257
    )
    r = ask(service, "region_macros", "large", bbox_um="[0,0,1,1]")
    assert r["status"] == "partial" and not r["data"]["answer"]
