"""Root observation keeps EF run ownership scoped to the requested design."""

import json
from unittest.mock import Mock

import pytest

from chip_evolve.core.command_requests import DesignCommand, WatchCommand
from chip_evolve.workflow import commands
from tests.test_local_business import deployment


@pytest.fixture
def observations(tmp_path, monkeypatch):
    config = deployment(tmp_path)
    config.design("gcd")["nickname"] = "orfs-name"
    config.design("aes")["nickname"] = "orfs-name"
    config.experiment("gcd", "our-flow")
    other = config.experiment("aes", "other-flow")
    (other.parent.parent / "gcd/linked").symlink_to(other, target_is_directory=True)
    client = Mock()
    client.health.return_value = {"workers": []}
    client.resources.return_value = {}
    monkeypatch.setattr("chip_evolve.core.jobs.Jobs", lambda *args: Mock(client=client))
    return config, client


def row(
    run_id,
    design="orfs-name",
    project="a2-flow",
    experiment="our-flow",
    status="running",
):
    return {
        "run_id": run_id,
        "task_id": "task-" + run_id,
        "design_id": design,
        "project_id": project,
        "experiment_id": experiment,
        "status": status,
    }


@pytest.mark.parametrize(
    ("design", "project", "experiment", "accepted"),
    [
        ("gcd", "root", None, True),
        ("orfs-name", "a2-flow", "our-flow", True),
        ("orfs-name", "a2-flow", "other-flow", False),
        ("orfs-name", "a2-flow", "../aes/other-flow", False),
        ("orfs-name", "a2-flow", "linked", False),
        ("orfs-name", "a2-flow", None, False),
        ("orfs-name", "root", "our-flow", False),
        ("aes", "a2-flow", "our-flow", False),
    ],
)
def test_watch_legacy_alias_requires_a_local_experiment(
    observations, capsys, design, project, experiment, accepted
):
    config, client = observations
    client.run.return_value = row("run", design, project, experiment)
    command = WatchCommand("gcd", "run")
    if accepted:
        assert commands.watch(config, command) == 0
        assert json.loads(capsys.readouterr().out)["run_id"] == "run"
    else:
        with pytest.raises(ValueError, match="another design"):
            commands.watch(config, command)
        client.health.assert_not_called()


def test_status_keeps_active_jobs_wire_and_scopes_aliases(observations, capsys):
    config, client = observations
    rows = [
        row("root", "gcd", "root", None, "queued"),
        row("legacy"),
        row("foreign-nickname", experiment="other-flow"),
        row("wrong-project", project="root"),
        row("foreign-design", "aes"),
    ]

    def runs(*, limit, offset, **filters):
        return [r for r in rows if all(r[k] == v for k, v in filters.items())][
            offset : offset + limit
        ]

    client.runs.side_effect = runs
    assert commands.status(config, DesignCommand("gcd")) == 0
    assert json.loads(capsys.readouterr().out) == {
        "design_id": "gcd",
        "experiments": [],
        "active_eda_jobs": [
            {"run_id": "root", "task_id": "task-root", "status": "queued"},
            {"run_id": "legacy", "task_id": "task-legacy", "status": "running"},
        ],
    }
