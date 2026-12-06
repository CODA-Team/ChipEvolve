"""Goal-generated validation inputs must be captured before they exist."""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from chip_evolve.core.config import Deployment, write
from chip_evolve.core.contracts import BusinessInputError
from chip_evolve.workflow import goal as native
from tests.contract_fixtures import specialist_request


@pytest.mark.parametrize("top", ["gcd", "ariane_tile"])
def test_prepare_declares_generated_csvs_before_running_eda(tmp_path: Path, top: str):
    experiment = tmp_path / "experiment"
    experiment.mkdir()
    inputs = tmp_path / "source-inputs"
    inputs.mkdir()
    files = {}
    for ext in ("def", "v", "sdc", "odb"):
        source = inputs / (top + "." + ext)
        source.write_text("unit input\n")
        files[ext] = str(source)
    pdk = tmp_path / "pdk"
    (pdk / "lib").mkdir(parents=True)
    (pdk / "setRC.tcl").write_text("# unit fixture\n")
    library = inputs / "unit.lib"
    library.write_text("unit library\n")
    official = tmp_path / "official"
    (official / "validity_check").mkdir(parents=True)
    (official / "validity_check/OpenROAD_utils.tcl").write_text("# unit fixture\n")
    deployment = Mock(spec=Deployment)
    campaign = tmp_path / "campaign.json"
    write(campaign, {"students": ["student_1", "student_2", "student_3", "student_4"]})
    deployment.value = {
        "professional": {
            "goal": {
                "source": str(tmp_path / "agent"),
                "official_checker": str(official),
                "pdk_template": str(pdk),
                "campaign_template": str(campaign),
            }
        },
        "tools": {"openroad": "openroad"},
    }
    deployment.design.return_value = {
        "top": top,
        "platform": "unit-pdk",
        "libraries": [{"path": str(library)}],
    }
    if top != "gcd":
        deployment.design.return_value["goal_prepare"] = {
            "threads": 6,
            "timeout_seconds": 1800,
        }
    jobs = Mock()
    observed = []

    class Prepared(Exception):
        pass

    def execute_prepare(key, command, **kwargs):
        if top == "gcd":
            assert command[1] == "-exit"
            assert (kwargs["cpu"], kwargs["seconds"]) == (2, 300)
        else:
            assert command[1:3] == ["-threads", "6"]
            assert (kwargs["cpu"], kwargs["seconds"]) == (6, 1800)
        bench = experiment / "inputs/benchmarks" / top
        assert not (bench / "node.csv").exists()
        assert not (bench / "nets.csv").exists()
        observed.extend(kwargs["capture"])
        # These outputs appear only while the tool runs.
        (bench / "node.csv").write_text("unit node output\n")
        (bench / "nets.csv").write_text("unit net output\n")
        raise Prepared

    jobs.command.side_effect = execute_prepare
    with (
        patch.object(
            native, "freeze", side_effect=lambda source, target, **kw: target.mkdir()
        ),
        patch.object(native, "Jobs", return_value=jobs),
        patch.object(
            native, "container", side_effect=lambda deployment, command: command
        ),
        pytest.raises(Prepared),
    ):
        native._run_goal_transport(
            deployment,
            specialist_request("goal", seconds=60, design=top),
            experiment,
            {"files": files, "run_id": "source-run"},
            tmp_path / "objective.json",
            tmp_path / "context.json",
        )
    bench = experiment / "inputs/benchmarks" / top
    assert set(observed) == {
        experiment / "prepare.tcl",
        *(bench / (top + "." + ext) for ext in ("def", "v", "sdc", "odb")),
        bench / "node.csv",
        bench / "nets.csv",
    }
    assert "write_node_and_net_files" in (experiment / "prepare.tcl").read_text()


def test_goal_rejects_student_counts_above_the_template_before_preparing_inputs(
    tmp_path,
):
    campaign = tmp_path / "campaign.json"
    write(campaign, {"students": ["only_student"]})
    deployment = Mock(spec=Deployment)
    deployment.value = {"professional": {"goal": {"campaign_template": str(campaign)}}}
    with (
        patch.object(native, "Jobs") as jobs,
        pytest.raises(BusinessInputError, match="template defines 1"),
    ):
        native._run_goal_transport(
            deployment,
            specialist_request("goal", candidates=2),
            tmp_path / "experiment",
            {},
            tmp_path / "objective.json",
            tmp_path / "context.json",
        )
    jobs.assert_not_called()
