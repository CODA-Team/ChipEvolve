"""A shared ID cannot make contradictory physical observations comparable."""

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from eda_toolkits.objectives import condition_id, objective_id
from openroad_platform_client import KernelClient

from chip_evolve.core.command_requests import CompareCommand, RunCommand
from chip_evolve.core.comparison_facts import compare
from chip_evolve.core.contracts import BusinessInputError
from chip_evolve.core.result_io import load_physical_result
from chip_evolve.workflow import commands
from tests.test_business_contracts import result_file
from tests.test_local_business import deployment


@pytest.fixture
def measured_pair(tmp_path):
    reference = result_file(tmp_path / "inputs")
    frame = json.loads(reference.read_bytes())
    goal_path = Path(frame["objective"])
    goal = json.loads(goal_path.read_bytes())
    extra_lib = goal_path.parent / "other.lib"
    extra_lib.write_bytes(b"another library")
    frozen = goal["conditions"]
    frozen["libraries"].append(
        {
            "path": str(extra_lib),
            "sha256": hashlib.sha256(extra_lib.read_bytes()).hexdigest(),
        }
    )
    frozen.update(
        toolchain={
            "image_sha256": "1" * 64,
            "orfs_commit": "orfs-release",
            "openroad_commit": "openroad-release",
        },
        propagated_clock=True,
        units={"time": "ns", "power": "W", "area": "um^2"},
        parasitics="full detailed-route extracted SPEF for each candidate",
    )
    goal["objective_id"] = objective_id(goal)
    goal_path.write_text(json.dumps(goal))
    frame.update(objective_id=goal["objective_id"], condition_id=condition_id(goal))
    frame["conditions"].update(
        sdc_sha256=frozen["sdc"]["sha256"],
        library_sha256=[row["sha256"] for row in reversed(frozen["libraries"])],
        toolchain=frozen["toolchain"],
        units=frozen["units"],
        propagated_clock=True,
        objective_id=frame["objective_id"],
        condition_id=frame["condition_id"],
        parasitics="full-route SPEF of this candidate",
    )
    reference.write_text(json.dumps(frame))
    candidate = tmp_path / "candidate.json"
    frame["run_id"] = "run-candidate"
    candidate.write_text(json.dumps(frame))
    return reference, candidate


@pytest.mark.parametrize(
    "field,value",
    [
        ("sdc_sha256", "9" * 64),
        ("library_sha256", ["9" * 64]),
        ("toolchain.image_sha256", "9" * 64),
        ("toolchain.orfs_commit", "different-revision"),
        ("toolchain.openroad_commit", "different-revision"),
        ("units.time", "ps"),
        ("units.power", "mW"),
        ("units.area", "nm^2"),
        ("propagated_clock", False),
        ("objective_id", "9" * 64),
        ("condition_id", "9" * 64),
    ],
)
def test_conflicting_observations_rejected_before_comparison_or_dispatch(
    measured_pair, tmp_path, monkeypatch, field, value
):
    reference, candidate = measured_pair
    config = deployment(tmp_path)
    frame = json.loads(candidate.read_bytes())
    target = frame["conditions"]
    *groups, key = field.split(".")
    for group in groups:
        target = target[group]
    target[key] = value
    candidate.write_text(json.dumps(frame))
    before = candidate.read_bytes()
    submit = Mock(side_effect=AssertionError("invalid conditions reached EF"))
    monkeypatch.setattr(KernelClient, "submit", submit)
    for action in (
        lambda: commands.compare(config, CompareCommand(candidate, reference)),
        lambda: commands.run_experiment(
            config, RunCommand(config.path, "gcd", "invalid", "eco", source=candidate)
        ),
        lambda: compare(json.loads(reference.read_bytes()), frame),
    ):
        with pytest.raises(BusinessInputError) as failure:
            action()
        assert failure.value.code == "identity_mismatch"
        assert failure.value.path == "$.conditions." + field
    submit.assert_not_called()
    assert not (config.state / "experiments").exists()
    assert candidate.read_bytes() == before


def test_equivalent_library_multiset_and_historical_missing_observations(
    measured_pair, tmp_path
):
    reference, candidate = measured_pair
    frame = json.loads(candidate.read_bytes())
    frame["conditions"]["library_sha256"].reverse()
    candidate.write_text(json.dumps(frame))
    config = deployment(tmp_path)
    assert commands.compare(config, CompareCommand(candidate, reference)) == 0
    del frame["conditions"]
    candidate.write_text(json.dumps(frame))
    raw = candidate.read_bytes()
    assert commands.compare(config, CompareCommand(candidate, reference)) == 0
    result = load_physical_result(candidate)
    assert result.conditions.units is None
    assert result.origin.sha256 == hashlib.sha256(raw).hexdigest()
    assert candidate.read_bytes() == raw


def test_different_rcx_models_make_results_incomparable(measured_pair, tmp_path):
    reference, candidate = measured_pair
    left, right = [json.loads(path.read_bytes()) for path in (reference, candidate)]
    left["conditions"]["rcx_model"] = {
        "set_rc_sha256": "1" * 64,
        "rcx_rules_sha256": "2" * 64,
    }
    right["conditions"]["rcx_model"] = {
        **left["conditions"]["rcx_model"],
        "rcx_rules_sha256": "3" * 64,
    }
    reference.write_text(json.dumps(left))
    candidate.write_text(json.dumps(right))

    assert left["condition_id"] == right["condition_id"]
    assert (
        load_physical_result(reference).conditions.rcx_model
        == left["conditions"]["rcx_model"]
    )
    for action in (
        lambda: compare(left, right),
        lambda: commands.compare(
            deployment(tmp_path), CompareCommand(candidate, reference)
        ),
    ):
        with pytest.raises(BusinessInputError) as failure:
            action()
        assert failure.value.code == "identity_mismatch"
        assert failure.value.path == "$.conditions.rcx_model"

    del right["conditions"]["rcx_model"]
    assert compare(left, right)["condition_id"] == left["condition_id"]


def test_explicit_pair_conflict_with_older_objective_without_units(tmp_path):
    root = tmp_path / "sources"
    reference, candidate = result_file(root, "a"), result_file(root, "b")
    for path, unit in ((reference, "W"), (candidate, "mW")):
        frame = json.loads(path.read_bytes())
        frame["conditions"]["units"] = {"time": "ns", "power": unit, "area": "um^2"}
        path.write_text(json.dumps(frame))
        load_physical_result(path)
    for action in (
        lambda: commands.compare(
            deployment(tmp_path), CompareCommand(candidate, reference)
        ),
        lambda: compare(
            json.loads(reference.read_bytes()), json.loads(candidate.read_bytes())
        ),
    ):
        with pytest.raises(BusinessInputError) as failure:
            action()
        assert failure.value.path == "$.conditions.units.power"


@pytest.mark.parametrize(
    "label,canonical,wrong",
    [("time", "1ns", "1ps"), ("power", "1W", "1mW"), ("distance", "1um", "1nm")],
)
def test_native_measurement_scale_must_match_common_metric_quantities(
    measured_pair, tmp_path, monkeypatch, label, canonical, wrong
):
    reference, candidate = measured_pair
    frame = json.loads(candidate.read_bytes())
    key = f"run__flow__platform__{label}_units"
    frame["metrics"][key] = canonical
    candidate.write_text(json.dumps(frame))
    load_physical_result(candidate)
    frame["metrics"][key] = wrong
    candidate.write_text(json.dumps(frame))
    config = deployment(tmp_path)
    submit = Mock(side_effect=AssertionError("incompatible metric scale reached EF"))
    monkeypatch.setattr(KernelClient, "submit", submit)
    for action in (
        lambda: commands.compare(config, CompareCommand(candidate, reference)),
        lambda: commands.run_experiment(
            config, RunCommand(config.path, "gcd", "bad-units", "eco", source=candidate)
        ),
        lambda: compare(json.loads(reference.read_bytes()), frame),
    ):
        with pytest.raises(BusinessInputError) as failure:
            action()
        assert failure.value.path == "$.metrics." + key
    submit.assert_not_called()
    assert not (config.state / "experiments").exists()


def test_sparse_history_binds_native_unit_to_other_results_declared_unit(tmp_path):
    root = tmp_path / "sources"
    reference, candidate = result_file(root, "a"), result_file(root, "b")
    # The historical objective has no units. Each result reports just one source of units.
    left, right = [json.loads(path.read_bytes()) for path in (reference, candidate)]
    left.pop("conditions")
    left["metrics"]["run__flow__platform__power_units"] = "1W"
    right["conditions"]["units"] = {"time": "ns", "power": "mW", "area": "um^2"}
    reference.write_text(json.dumps(left))
    candidate.write_text(json.dumps(right))
    config = deployment(tmp_path)
    for action in (
        lambda: commands.compare(config, CompareCommand(candidate, reference)),
        lambda: compare(left, right),
    ):
        with pytest.raises(BusinessInputError) as failure:
            action()
        assert failure.value.path == "$.conditions.units.power"
    del left["metrics"]["run__flow__platform__power_units"]
    reference.write_text(json.dumps(left))
    assert commands.compare(config, CompareCommand(candidate, reference)) == 0
