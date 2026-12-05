"""A calibrated native batch deadline must reach Flow without changing its search."""

from tests.contract_fixtures import specialist_request, unit_native_admission

from unittest.mock import patch

import pytest

from chip_evolve.core.config import Deployment, read, write
from chip_evolve.workflow.flow import _run_flow_transport as run_flow


@pytest.fixture(autouse=True)
def native_capacity_collaborator(monkeypatch):
    # Scope is this offline native-transport test module, not root admission tests.
    monkeypatch.setattr(
        "chip_evolve.workflow.flow.admit_native_profile", unit_native_admission
    )


def fixture(tmp_path, execution=None):
    path = tmp_path / "local.json"
    binding = {"python": "/native/bin/python"}
    if execution is not None:
        binding["execution"] = execution
    write(
        path,
        {
            "schema_version": "chip-evolve.local.v1",
            "state_root": str(tmp_path / "runtime"),
            "kernel_url": "http://localhost:1",
            "data_url": "http://localhost:2",
            "professional": {"flow": binding},
            "designs": {
                "jpeg": {
                    "platform": "asap7",
                    "nickname": "jpeg",
                    "clock_period_ns": 0.545,
                }
            },
        },
    )
    d = Deployment(path)
    experiment = d.experiment("jpeg", "budget")
    source = experiment / "source"
    (source / "flow/designs/asap7/jpeg").mkdir(parents=True)
    (source / "config").mkdir()
    sdc = tmp_path / "source.sdc"
    sdc.write_text(
        "set_cmd_units -time ps\ncreate_clock -name clk -period 545 [get_ports clk]\n"
    )
    profile = tmp_path / "profile.json"
    write(
        profile,
        {"toolchain": {"binaries": {k: {"sha256": k} for k in ("openroad", "yosys")}}},
    )
    args = specialist_request(
        "flow",
        design="jpeg",
        flow_recipe="legacy",
        seconds=36000,
        rounds=2,
        candidates=50,
    )
    return d, args, experiment, source, sdc, profile


@pytest.mark.parametrize(
    "execution,expected",
    [
        (None, (8, 24, 7200)),
        (
            {"threads": 16, "memory_gib": 32, "stage_timeout_seconds": 14400},
            (16, 32, 14400),
        ),
    ],
)
def test_budget_reaches_native_command_and_ef_reservation(
    tmp_path, execution, expected
):
    d, args, experiment, source, sdc, profile = fixture(tmp_path, execution)
    with (
        patch("chip_evolve.workflow.flow.flow_source", return_value=source),
        patch("chip_evolve.workflow.flow.tool_profile", return_value=profile),
        patch("chip_evolve.workflow.flow.invoke") as invoke,
        patch(
            "chip_evolve.workflow.flow.collect_flow", return_value={"delivered": True}
        ),
    ):
        assert run_flow(
            d,
            args,
            experiment,
            {"files": {"sdc": str(sdc)}},
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "result.json",
        ) == {"delivered": True}
    command, _, env, _, seconds = invoke.call_args.args
    settings = read(experiment / "platform.json")
    threads, memory, stage = expected
    assert command[command.index("--cpus") + 1] == str(threads)
    assert command[command.index("--timeout") + 1] == str(stage) + "s"
    assert command[command.index("-i") + 1] == "2"
    assert command[command.index("-r") + 1] == "50"
    assert command[command.index("-o") + 1] == "TNS_EVAL"
    assert command[command.index("-s") + 1] == "gwtw"
    assert {"-A", "-P", "-F"} <= set(command)
    expected_sdc = source / "flow/designs/asap7/jpeg/jpeg_encoder15_7nm.sdc"
    assert env["DRP_SDC_TEMPLATE"] == str(expected_sdc)
    assert "-period $clk_period" in expected_sdc.read_text()
    assert (
        expected_sdc.read_bytes()
        == expected_sdc.with_name("constraint.sdc").read_bytes()
    )
    assert settings["threads"] == threads
    assert settings["resources"]["memory_bytes"] == memory << 30
    assert settings["stage_timeout_seconds"] == stage
    assert settings["timeout_seconds"] == seconds == 36000
    assert settings["deadline_epoch"] > 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("threads", 0),
        ("memory_gib", -1),
        ("stage_timeout_seconds", "4h"),
        ("threads", True),
        ("stage_timeout_seconds", 1.5),
        ("clean_identity_quota", 0),
        ("clean_identity_quota", True),
    ],
)
def test_invalid_budget_fails_before_preparing_native_files(tmp_path, field, value):
    d, args, experiment, *_ = fixture(tmp_path, {field: value})
    with (
        patch("chip_evolve.workflow.flow.flow_source") as prepare,
        pytest.raises(ValueError, match=field),
    ):
        run_flow(
            d,
            args,
            experiment,
            {},
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "result.json",
        )
    prepare.assert_not_called()


def test_explicit_campaign_settings_reach_native_search(tmp_path):
    d, args, experiment, source, sdc, profile = fixture(tmp_path)
    d.value["professional"]["flow"].update(
        seed=29,
        objective="combo",
        selection="elitist",
        agentic=False,
        predictor=False,
        fresh=False,
        extra_args=["--weight-wl", "0.25", "--weight-ecp", "0.75"],
    )
    with (
        patch("chip_evolve.workflow.flow.flow_source", return_value=source),
        patch("chip_evolve.workflow.flow.tool_profile", return_value=profile),
        patch("chip_evolve.workflow.flow.invoke") as invoke,
        patch("chip_evolve.workflow.flow.collect_flow", return_value={}),
    ):
        run_flow(
            d,
            args,
            experiment,
            {"files": {"sdc": str(sdc)}},
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "result.json",
        )
    command = invoke.call_args.args[0]
    assert command[command.index("--seed") + 1] == "29"
    assert command[command.index("-o") + 1] == "combo"
    assert command[command.index("-s") + 1] == "elitist"
    assert {"-A", "-P", "-F"}.isdisjoint(command)
    assert command[-4:] == ["--weight-wl", "0.25", "--weight-ecp", "0.75"]


def test_explicit_clean_identity_quota_reaches_the_frozen_native_config(tmp_path):
    d, args, experiment, source, sdc, profile = fixture(
        tmp_path, {"clean_identity_quota": 2}
    )
    policy = source / "flow/drp_config.json"
    write(policy, {"gwtw": {"clean_identity_quota": 10, "beta": 2}})
    with (
        patch("chip_evolve.workflow.flow.flow_source", return_value=source),
        patch("chip_evolve.workflow.flow.tool_profile", return_value=profile),
        patch("chip_evolve.workflow.flow.invoke"),
        patch("chip_evolve.workflow.flow.collect_flow", return_value={}),
    ):
        run_flow(
            d,
            args,
            experiment,
            {"files": {"sdc": str(sdc)}},
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "result.json",
        )
    assert read(policy)["gwtw"] == {"clean_identity_quota": 2, "beta": 2}


def test_stage_memory_is_explicit_without_changing_search_or_default(tmp_path):
    d, args, experiment, source, sdc, profile = fixture(
        tmp_path,
        {"memory_gib": 12, "stage_memory_gib": {"place": 8, "cts": 8}},
    )
    with (
        patch("chip_evolve.workflow.flow.flow_source", return_value=source),
        patch("chip_evolve.workflow.flow.tool_profile", return_value=profile),
        patch("chip_evolve.workflow.flow.invoke") as invoke,
        patch("chip_evolve.workflow.flow.collect_flow", return_value={}),
    ):
        run_flow(
            d,
            args,
            experiment,
            {"files": {"sdc": str(sdc)}},
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "result.json",
        )
    settings = read(experiment / "platform.json")
    assert settings["resources"] == {"memory_bytes": 12 << 30, "processes": 2048}
    assert settings["stage_resources"] == {
        stage: {"memory_bytes": 8 << 30, "processes": 2048}
        for stage in ("place", "cts")
    }
    command = invoke.call_args.args[0]
    for option, value in (
        ("--cpus", "8"),
        ("--timeout", "7200s"),
        ("-i", "2"),
        ("-r", "50"),
        ("--seed", "42"),
    ):
        assert command[command.index(option) + 1] == value


@pytest.mark.parametrize(
    "stages", [None, [], {"route": 8}, {"place": 0}, {"cts": True}, {"eval_final": "8"}]
)
def test_invalid_stage_memory_fails_before_preparing_files(tmp_path, stages):
    d, args, experiment, *_ = fixture(tmp_path, {"stage_memory_gib": stages})
    with (
        patch("chip_evolve.workflow.flow.flow_source") as prepare,
        pytest.raises(ValueError, match="stage_memory_gib"),
    ):
        run_flow(
            d,
            args,
            experiment,
            {},
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "result.json",
        )
    prepare.assert_not_called()
