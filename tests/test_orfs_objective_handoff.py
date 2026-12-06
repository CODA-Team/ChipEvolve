"""The ORFS CLI preserves an explicitly supplied common acceptance goal."""

import zipfile
from pathlib import Path

import pytest

from chip_evolve.core.command_requests import RunCommand
from chip_evolve.core.config import read, write
from chip_evolve.core.contracts import BusinessInputError
from chip_evolve.core.jobs import Jobs
from chip_evolve.execution import physical
from chip_evolve.workflow.cli import main
from chip_evolve.workflow.commands import run_experiment
from chip_evolve.workflow.recovery import recover
from tests.contract_fixtures import unit_admission
from tests.test_business_contracts import result_file
from tests.test_local_business import deployment


@pytest.mark.parametrize("explicit", [False, True])
def test_orfs_cli_passes_original_objective_to_physical_boundary(
    tmp_path, monkeypatch, explicit
):
    unit_admission(monkeypatch, orchestration=True)
    d = deployment(tmp_path)
    objective = tmp_path / "original-objective.json"
    objective.write_bytes(
        (
            result_file(tmp_path / "valid-result").parents[1] / "objective.json"
        ).read_bytes()
    )
    seen = []

    def baseline(deployment, design_id, experiment, seconds, *, objective=None):
        seen.append((design_id, seconds, objective))
        return {"run_id": "measured", "metrics": {}}

    monkeypatch.setattr("chip_evolve.execution.physical.baseline", baseline)
    monkeypatch.chdir(tmp_path)
    argv = [
        "chip-evolve",
        "--config",
        str(d.path),
        "run",
        "--design",
        "gcd",
        "--capability",
        "orfs",
        "--key",
        "control",
        "--seconds",
        "123",
    ]
    if explicit:
        argv += ["--objective", "original-objective.json"]
    monkeypatch.setattr("sys.argv", argv)
    assert main() == 0
    assert seen == [("gcd", 123, objective if explicit else None)]
    saved = read(tmp_path / "experiments/gcd/control/request.json")
    assert saved["objective"] == (str(objective) if explicit else None)


@pytest.mark.parametrize("explicit", [False, True])
def test_orfs_recovery_preserves_the_requested_goal(tmp_path, monkeypatch, explicit):
    d = deployment(tmp_path)
    folder = d.experiment("gcd", "interrupted")
    objective = tmp_path / "strict-goal.json"
    write(objective, {"objective_id": "strict-original", "power_max": 0.001})
    write(
        folder / "request.json",
        {
            "design": "gcd",
            "capability": "orfs",
            "seconds": 600,
            "objective": str(objective) if explicit else None,
        },
    )
    seen = []

    def baseline(deployment, design, experiment, seconds, *, objective=None):
        seen.append(objective)
        return {"design_id": design, "run_id": "same-physical-run"}

    monkeypatch.setattr("chip_evolve.execution.physical.baseline", baseline)
    elsewhere = tmp_path / "other-directory"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    recover(d, "gcd", "interrupted")
    assert seen == [objective if explicit else None]
    assert read(objective)["power_max"] == 0.001


def test_freezing_objective_rejects_unsupported_hard_constraint(tmp_path):
    d = deployment(tmp_path)
    measured = read(result_file(tmp_path / "reference"))
    conditions = read(measured["objective"])["conditions"]
    d.value["toolchain"] = {}
    d.design("gcd").update(
        libraries=conditions["libraries"],
        sdc=conditions["sdc"]["path"],
        corner=conditions["corner"],
        clock_period_ns=conditions["clock_period_ns"],
        goal_limits={"setup_wns_ns_min": 0},
    )
    experiment = d.experiment("gcd", "unsupported-limit")
    with pytest.raises(BusinessInputError, match="unsupported_constraint") as caught:
        physical.freeze_goal(d, "gcd", experiment, measured)
    assert caught.value.path == "$.constraints.setup_wns_ns_min"
    assert not (experiment / "objective.json").exists()


def test_baseline_rejects_missing_native_max_cap_before_publication(
    tmp_path, monkeypatch
):
    unit_admission(monkeypatch, orchestration=True)
    d = deployment(tmp_path)
    measured = read(result_file(tmp_path / "reference"))
    conditions = read(measured["objective"])["conditions"]
    template = tmp_path / "design.mk"
    template.write_text("export DESIGN_NAME = gcd\n")
    d.value.update(
        toolchain={},
        runtime={"executable": "runtime", "image": "image", "bind_roots": []},
        tools={"openroad": "openroad"},
    )
    d.design("gcd").update(
        libraries=conditions["libraries"],
        sdc=conditions["sdc"]["path"],
        corner=conditions["corner"],
        clock_period_ns=conditions["clock_period_ns"],
        orfs_config="design.mk",
        orfs_config_template=str(template),
    )
    missing = "finish__timing__drv__max_cap"
    del measured["metrics"][missing]

    def materialize(_jobs, _record, kind, destination, **_options):
        if kind == "flow_archive":
            with zipfile.ZipFile(destination, "w") as archive:
                archive.writestr(
                    "flow/logs/5_2_route.json",
                    '{"detailedroute__route__drc_errors": 0}',
                )
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text("native input")
        return {"artifact_id": kind}

    def command(_jobs, _key, argv, **_options):
        write(Path(argv[argv.index("-metrics") + 1]), measured["metrics"])
        return {"run": {"run_id": "measurement", "status": "succeeded"}}

    monkeypatch.setattr(Jobs, "submit", lambda *a, **kw: {"run": {"run_id": "orfs"}})
    monkeypatch.setattr(Jobs, "materialize", materialize)
    monkeypatch.setattr(Jobs, "command", command)
    monkeypatch.setattr(Jobs, "log", lambda *a: "Total 0.1 0.2 0.7 1\n")
    monkeypatch.setattr(
        physical,
        "publish",
        lambda *a: pytest.fail("Invalid metrics reached publication"),
    )
    with pytest.raises(BusinessInputError, match=missing):
        run_experiment(d, RunCommand(d.path, "gcd", "missing-metric", "orfs"))

    experiment = tmp_path / "experiments/gcd/missing-metric"
    status = read(experiment / "status.json")
    assert status["status"] == "failed"
    assert status["error_type"] == "BusinessInputError"
    assert missing in status["detail"]
    assert not (experiment / "result.json").exists()
