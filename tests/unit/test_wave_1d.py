import json
import shutil
from unittest.mock import Mock, patch

import pytest

from goalevolve.core.models import Hypothesis, Parent
from goalevolve.evaluation.contest2026 import (
    Contest2026Config,
    Contest2026OpenROADEvaluator,
    _read_metrics,
    official_four_check,
)
from goalevolve.execution.execution import ExecutionPolicy
from goalevolve.execution.workspace import IsolatedWorkspace


def test_failed_checkpoint_copy_leaves_promotion_incomplete_and_retryable(tmp_path):
    source = tmp_path / "candidate"
    source.mkdir()
    checkpoint = tmp_path / "post_route.odb"
    checkpoint.write_bytes(b"winner\x00ODB")
    parent = Parent("baseline", {}, "base", "base", 1.0)
    candidate = Parent("winner", {}, "commit", "winner", 0.0)
    provider = IsolatedWorkspace()
    promote = dict(
        state_root=tmp_path, parent=parent, candidate=candidate, candidate_source=source,
        candidate_artifacts={"checkpoint_post_route_db": str(checkpoint)},
    )
    promotion = tmp_path / "parents" / candidate.source_hash
    marker = promotion / ".source_snapshot_complete"

    def interrupted_copy(_source, destination):
        destination.write_bytes(b"partial")
        raise OSError("checkpoint copy interrupted")

    with patch.object(shutil, "copy2", side_effect=interrupted_copy), pytest.raises(
        OSError, match="checkpoint copy interrupted"
    ):
        provider.promote_candidate(**promote)

    assert not marker.exists()
    provider.promote_candidate(**promote)
    assert marker.is_file()
    assert (promotion / "design_checkpoint.odb").read_bytes() == checkpoint.read_bytes()


@pytest.mark.parametrize(
    "path,operation",
    [("CMakeLists.txt", "edit"), ("src/grt/extra.bin", "add"), ("src/grt/settings.json", "delete")],
)
def test_full_tree_preflight_rejects_outside_edit_before_build(tmp_path, path, operation):
    allowed = "src/rsz/Policy.cc"
    seed = tmp_path / "seed"
    (seed / allowed).parent.mkdir(parents=True)
    (seed / allowed).write_text("int policy = 1;\n")
    if operation != "add":
        (seed / path).parent.mkdir(parents=True, exist_ok=True)
        (seed / path).write_text("original\n")
    parent = Parent("baseline", {}, "base", "base", 0.0)
    workspace = IsolatedWorkspace(seed).prepare(
        state_root=tmp_path, round_index=1, student_id="student_1", parent=parent
    )
    source = workspace / "source"
    (source / allowed).write_text("int policy = 2;\n")
    target = source / path
    if operation == "delete":
        target.unlink()
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"edited\n" if operation == "edit" else b"\x00\xff")
    evaluator = Contest2026OpenROADEvaluator(
        Contest2026Config("unit", tmp_path, seed, allowed_patch_roots=("src/rsz",))
    )
    evaluator._build = Mock()
    hypothesis = Hypothesis("h", "timing", "claim", (allowed,), (), (), "repair")

    candidate = evaluator.evaluate(
        contract=None, parent=parent, hypothesis=hypothesis, student_id="student_1",
        workspace=workspace, round_index=1,
    )

    report = json.loads(candidate.artifacts["preflight"])
    assert not report["ok"]
    assert set(report["changed_files"]) == {allowed, path}
    assert f"outside_allowed_patch_surface:{path}" in report["violations"]
    evaluator._build.assert_not_called()


@pytest.mark.parametrize("tns,unit", [(-1200, "ps"), (-1.2, "ns"), (-1.2e-9, "s")])
def test_official_metrics_normalize_time_and_sum_electrical_drvs(tmp_path, tns, unit):
    metrics = tmp_path / "metrics.csv"
    metrics.write_text(
        "design,tns,time_unit,slew_over_count,cap_over_count,fanout_over_count\n"
        f"unit,{tns},{unit},0,2,3\n"
    )
    parsed = _read_metrics(metrics)
    assert parsed["tns_abs_ns"] == pytest.approx(1.2)
    assert parsed["drv_count"] == 5
    assert parsed["slew_over_count"] == 0
    assert parsed["cap_over_count"] == 2
    assert parsed["fanout_over_count"] == 3


def test_official_metrics_reject_negative_dynamic_power(tmp_path):
    metrics = tmp_path / "metrics.csv"
    metrics.write_text("design,total_power,leakage_power\nunit,1,2\n")
    with pytest.raises(ValueError, match="Negative dynamic_power_pw"):
        _read_metrics(metrics)


@pytest.mark.parametrize("final_is_valid", [True, False])
def test_official_four_check_uses_final_netlist_over_pre_repair(tmp_path, final_is_valid):
    pre, post = tmp_path / "unit", tmp_path / "output"
    valid = "input clk;\nDFF_X1 state (.D(d), .Q(q), .CK(clk));\n"
    invalid = "input clk;\n"
    for directory in (pre, post):
        directory.mkdir()
        (directory / "node.csv").write_text("name,master,type,x,y\n")
        (directory / "nets.csv").write_text("")
    (pre / "unit.v").write_text(valid)
    (post / "pre_repair.v").write_text(invalid if final_is_valid else valid)
    final = post / "unit.v"
    final.write_text(valid if final_is_valid else invalid)
    (post / "post_placement.v").write_text(invalid if final_is_valid else valid)
    log = post / "official_4of4.log"

    passed, _ = official_four_check(
        pre_opt=pre, post_opt=post, post_netlist=final, output_log=log,
        policy=ExecutionPolicy(retries=0, min_free_gb=0.0),
    )

    assert passed == final_is_valid
    assert f"Post-opt Verilog: {final}" in log.read_text()
    assert f"SUMMARY: {4 if final_is_valid else 3}/4 checks passed" in log.read_text()
