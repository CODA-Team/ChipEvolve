"""Independent replay retains the completed routing boundary of its input."""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from chip_evolve.core.config import read, write
from chip_evolve.core.jobs import Jobs, digest
from chip_evolve.execution import physical
from chip_evolve.execution.delivery import checkpoint
from chip_evolve.workflow import validation
from tests.test_local_business import deployment


def check_preserved_routing_guard(route_script, tmp_path):
    start = route_script.index("set signal_wire_count")
    end = route_script.index("drt::check_drc")
    fixture = tmp_path / "guard.tcl"
    fixture.write_text(
        """proc wired {method} {return [dict get {getSigType SIGNAL getWire wire} $method]}
proc incomplete {method} {
    return [dict get {getSigType SIGNAL getWire NULL getITerms {instPin} getBTerms {port}} $method]
}
proc one_pin {method} {
    return [dict get {getSigType SIGNAL getWire NULL getITerms {} getBTerms {port}} $method]
}
proc ground {method} {return GROUND}
proc block {method} {return $::argv}
namespace eval ord {proc get_db_block {} {return block}}
namespace eval utl {proc metric_integer {name value} {puts "$name $value"}}
"""
        + route_script[start:end]
    )
    for nets, unrouted in (
        (["wired", "one_pin", "ground"], 0),
        (["wired", "incomplete"], 1),
    ):
        result = subprocess.run(
            ["tclsh", str(fixture), *nets], capture_output=True, text=True, check=False
        )
        assert "platform__signal_wire_count 1" in result.stdout
        assert f"platform__unrouted_signal_net_count {unrouted}" in result.stdout
        assert result.returncode == unrouted
        if unrouted:
            assert "Routed delivery has unrouted multi-pin signal nets" in result.stderr


@pytest.mark.parametrize(
    "stage,drc,preserve",
    [("detailed_route", 0, True), ("detailed_route", 54, False), (None, None, False)],
)
@pytest.mark.parametrize("platform", ["asap7", "nangate45"])
@pytest.mark.parametrize(
    "orfs_request", [False, True, "native-action", "unrelated-invalid-json"]
)
def test_replay_uses_the_original_routed_boundary(
    tmp_path, monkeypatch, stage, drc, preserve, platform, orfs_request
):
    d = deployment(tmp_path)
    d.value.update(
        runtime={"executable": "runtime", "image": "image", "bind_roots": []},
        tools={"openroad": "openroad"},
    )
    sdc = tmp_path / "design.sdc"
    sdc.write_text("original constraints")
    d.value["designs"]["gcd"] = {"platform": platform, "libraries": [], "sdc": str(sdc)}
    objective = tmp_path / "goal.json"
    write(
        objective,
        {
            "design_id": "gcd",
            "conditions": {
                "libraries": [],
                "sdc": {"path": str(sdc), "sha256": digest(sdc)},
            },
        },
    )
    original = d.experiment("gcd", "original")
    odb = original / "native.odb"
    odb.write_bytes(b"original routed geometry")
    pdk = original / platform
    pdk.mkdir()
    for name in ["setRC.tcl", "rcx_patterns.rules"]:
        (pdk / name).write_text("original RC model")
    method: dict[str, Any] = {"kind": "native-ECO" if stage else "native-search"}
    if stage:
        method.update(
            physical_stage=stage,
            route_drc=drc,
            route_drc_evidence={"artifact_id": "original-native-counter"},
        )
    checkpoint(
        original,
        design_id="gcd",
        odb=odb,
        producer="original-producer",
        objective=objective,
        pdk=pdk,
        native_method=method,
    )
    result = original / "result.json"
    write(
        result,
        {"design_id": "gcd", "native_method": method, "objective": str(objective)},
    )
    if orfs_request is True:
        write(
            original / "request.json",
            {"design": "gcd", "capability": "orfs", "seconds": 900},
        )
    elif orfs_request == "native-action":
        write(original / "request.json", {"kind": "native-two-cell-electrical"})
    elif orfs_request == "unrelated-invalid-json":
        (original / "request.json").write_text("{not a business request}")
    frozen = {
        str(p): digest(p) for p in [odb, result, original / "delivery-checkpoint.json"]
    }
    replay = d.experiment("gcd", "replay")
    calls = []
    standalone_drc = 0 if preserve and platform == "asap7" else 17

    def command(self, key, argv, **options):
        script = (replay / "qualification/route.tcl").read_text()
        assert options["parent"] == "original-producer"
        for action in ["dbWire_destroy", "global_route", "detailed_route -"]:
            assert (action in script) is not preserve
        assert ("check_drc -output_file" in script) is preserve
        assert "extract_parasitics" in script
        assert (replay / "inputs/checkpoint.odb").read_bytes() == odb.read_bytes()
        metrics = {"route__drc_errors": standalone_drc}
        if preserve:
            check_preserved_routing_guard(script, tmp_path)
            metrics["platform__unrouted_signal_net_count"] = 0
        write(replay / "qualification/native-metrics.json", metrics)
        calls.append(key)
        return {"run": {"run_id": "independent-extraction"}}

    monkeypatch.setattr(Jobs, "command", command)
    monkeypatch.setattr(
        physical,
        "baseline",
        lambda *a, **kw: pytest.fail("A saved checkpoint must not restart synthesis"),
    )
    monkeypatch.setattr(physical, "measure", lambda *a, **kw: {"run_id": "measured"})
    monkeypatch.setattr(physical, "publish", lambda _jobs, frame, **kw: frame)
    monkeypatch.setattr("chip_evolve.execution.delivery.maybe_collect", lambda *a: None)
    frame = validation.replay(d, result, replay)
    assert calls == ["qualification"]
    assert frame["native_method"]["kind"] == "independent-routing-replay"
    assert frame["native_method"]["original_result"] == str(result)
    assert frame["route_drc"] == (0 if preserve else 17)
    qualification = frame["qualification"]
    if preserve:
        assert qualification["drc_method"] == "native_detailed_route_receipt"
        assert qualification["standalone_drc_markers"] == standalone_drc
        assert qualification["drc_disagreement"] is (standalone_drc != drc)
    else:
        assert qualification["drc_method"] == "independent_detailed_route"
    if stage:
        for name in ["physical_stage", "route_drc", "route_drc_evidence"]:
            assert frame["native_method"][name] == method[name]
    assert all(digest(Path(p)) == sha for p, sha in frozen.items())
    assert read(replay / "delivery-checkpoint.json")["producer"] == "original-producer"
