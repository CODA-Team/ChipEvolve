"""Professional handoffs preserve routed work and pursue the business timing goal."""

import pytest

from chip_evolve.core.config import write
from chip_evolve.core.jobs import Jobs, digest
from chip_evolve.execution import physical
from chip_evolve.execution.delivery import checkpoint, finish
from chip_evolve.workflow.goal import _goal_targets
from tests.test_local_business import deployment


@pytest.mark.parametrize("baseline_tns", [0.0061528841, 2.000549078])
def test_goal_closes_timing_without_replacing_declared_power_targets(
    tmp_path, baseline_tns
):
    objective = tmp_path / "objective.json"
    write(objective, {"constraints": {"setup_tns_ns_min": 0}})
    targets = {
        "dynamic_power_pw": 37,
        "leakage_power_pw": 4,
        "tns_abs_ns": baseline_tns,
    }
    assert _goal_targets(targets, objective) == {
        "dynamic_power_pw": 37,
        "leakage_power_pw": 4,
        "tns_abs_ns": 0,
    }
    assert targets["tns_abs_ns"] == baseline_tns


@pytest.mark.parametrize(
    "physical_stage,native_drc,preserve",
    [
        (None, None, False),
        ("detailed_route", 0, True),
        ("detailed_route", 54, False),
        ("detailed_route", None, False),
    ],
)
@pytest.mark.parametrize(
    "design_id,memory_gib,timeout_seconds",
    [("gcd", 4, None), ("ibex", 12, None), ("ariane", 32, 7200)],
)
def test_delivery_routes_only_when_the_checkpoint_requires_it(
    tmp_path,
    monkeypatch,
    physical_stage,
    native_drc,
    preserve,
    design_id,
    memory_gib,
    timeout_seconds,
):
    d = deployment(tmp_path)
    d.value.update(
        runtime={"executable": "runtime", "image": "image", "bind_roots": []},
        tools={"openroad": "openroad"},
    )
    d.value["designs"][design_id] = {
        "libraries": [],
        "sdc": str(tmp_path / "design.sdc"),
        "orfs_execution": {"memory_gib": memory_gib},
    }
    sdc = tmp_path / "design.sdc"
    sdc.write_text("frozen common measurement SDC\n")
    if timeout_seconds is not None:
        d.value["designs"][design_id]["orfs_execution"]["timeout_seconds"] = (
            timeout_seconds
        )
    experiment = d.experiment(design_id, "routed" if preserve else "global")
    odb = tmp_path / "parent.odb"
    odb.write_bytes(b"actual native geometry")
    objective = tmp_path / "objective.json"
    write(
        objective,
        {
            "design_id": design_id,
            "conditions": {
                "libraries": [],
                "sdc": {"path": str(sdc), "sha256": digest(sdc)},
            },
        },
    )
    pdk = tmp_path / "pdk"
    pdk.mkdir()
    for name in ["setRC.tcl", "rcx_patterns.rules"]:
        (pdk / name).write_text("frozen RC")
    native = {"kind": "native-ECO" if physical_stage else "native-search"}
    if physical_stage:
        native["physical_stage"] = physical_stage
        native["route_drc"] = native_drc
    checkpoint(
        experiment,
        design_id=design_id,
        odb=odb,
        producer="actual-native-run",
        objective=objective,
        pdk=pdk,
        native_method=native,
    )
    requests = []

    def command(self, key, argv, **options):
        assert options["parent"] == "actual-native-run"
        assert options["memory_gib"] == memory_gib
        assert options["seconds"] == (timeout_seconds or 1800)
        script = (experiment / "qualification/route.tcl").read_text()
        for operation in ["dbWire_destroy", "global_route", "detailed_route -"]:
            assert (operation in script) is not preserve
        assert ("check_drc -output_file" in script) is preserve
        assert ("Routed delivery requires existing signal wires" in script) is preserve
        assert "extract_parasitics" in script
        metrics = {"route__drc_errors": 99 if preserve else 0}
        if preserve:
            metrics["platform__unrouted_signal_net_count"] = 0
        write(experiment / "qualification/native-metrics.json", metrics)
        requests.append(options)
        return {"run": {"run_id": "extraction"}}

    monkeypatch.setattr(Jobs, "command", command)
    monkeypatch.setattr(physical, "measure", lambda *a, **kw: {"run_id": "measured"})
    monkeypatch.setattr(physical, "publish", lambda _jobs, frame, **kw: frame)
    monkeypatch.setattr("chip_evolve.execution.delivery.maybe_collect", lambda *a: None)
    frame = finish(d, experiment)
    assert len(requests) == 1
    assert frame["route_drc"] == 0
    assert frame["native_method"] == native
    qualification = frame["qualification"]
    if preserve:
        assert qualification["standalone_drc_markers"] == 99
        assert qualification["drc_method"] == "native_detailed_route_receipt"
        assert qualification["drc_disagreement"] is True
    else:
        assert qualification["drc_method"] == "independent_detailed_route"
    assert odb.read_bytes() == b"actual native geometry"
    assert (
        qualification.get("routing_action") == "preserved_native_detailed_route"
    ) is preserve
