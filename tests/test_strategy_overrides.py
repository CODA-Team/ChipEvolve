"""Per-run --strategy KEY=VALUE overrides validate cleanly and reach native adapters."""

import sys
from dataclasses import replace
from unittest.mock import patch

import pytest

from chip_evolve.core.command_requests import RunCommand
from chip_evolve.core.contracts import (
    BusinessInputError,
    parse_strategy_items,
    validate_strategy,
)
from chip_evolve.workflow import cli
from chip_evolve.workflow.flow import _run_flow_transport as run_flow
from tests.contract_fixtures import unit_native_admission
from tests.test_flow_execution_budget import fixture as flow_fixture


@pytest.mark.parametrize(
    ("capability", "raw", "expected"),
    [
        (
            "flow",
            [
                "objective=combo",
                "selection=elitist",
                "agentic=true",
                "no_llm=true",
                "predictor=false",
                "fresh=false",
                "num_kill=3",
                "weight_wl=0.4",
                "weight_ecp=0.6",
                "max_concurrent_runs=4",
                "seed=7",
            ],
            (
                ("objective", "combo"),
                ("selection", "elitist"),
                ("agentic", True),
                ("no_llm", True),
                ("predictor", False),
                ("fresh", False),
                ("num_kill", 3),
                ("weight_wl", 0.4),
                ("weight_ecp", 0.6),
                ("max_concurrent_runs", 4),
                ("seed", 7),
            ),
        ),
        (
            "dpl",
            [
                "start_kind=default_negotiation",
                "max_parallel=3",
                "runtime_multiplier=2.5",
            ],
            (
                ("start_kind", "default_negotiation"),
                ("max_parallel", 3),
                ("runtime_multiplier", 2.5),
            ),
        ),
        (
            "goal",
            ["promotion_policy=power_first", "repository_graph=off"],
            (("promotion_policy", "power_first"), ("repository_graph", "off")),
        ),
        (
            "eco",
            ["path_group=reg2out", "drt_every_iter=false"],
            (("path_group", "reg2out"), ("drt_every_iter", False)),
        ),
    ],
)
def test_parse_strategy_items_accepts_valid_specialist_overrides(
    capability, raw, expected
):
    assert parse_strategy_items(capability, raw) == expected


@pytest.mark.parametrize(
    ("capability", "raw", "code"),
    [
        ("orfs", ["objective=wl"], "invalid_mode"),
        ("flow", ["badformat"], "invalid_strategy"),
        ("flow", ["unknown=1"], "invalid_strategy"),
        ("flow", ["objective=wl", "objective=ecp"], "invalid_strategy"),
        ("flow", ["objective=bogus"], "invalid_strategy"),
        ("flow", ["objective=wl", "predictor=true"], "invalid_strategy"),
        ("flow", ["no_llm=true", "agentic=false"], "invalid_strategy"),
        ("flow", ["objective=ecp", "weight_wl=0.5"], "invalid_strategy"),
        ("flow", ["weight_wl=nan"], "invalid_strategy"),
        ("dpl", ["start_kind=unknown"], "invalid_strategy"),
        ("dpl", ["max_parallel=0"], "invalid_strategy"),
        ("dpl", ["runtime_multiplier=0"], "invalid_strategy"),
        ("goal", ["promotion_policy=bogus"], "invalid_strategy"),
        ("goal", ["repository_graph=maybe"], "invalid_strategy"),
        ("eco", ["path_group=   "], "invalid_strategy"),
        ("eco", ["drt_every_iter=maybe"], "invalid_strategy"),
    ],
)
def test_parse_strategy_items_rejects_invalid_or_contradictory_overrides(
    capability, raw, code
):
    with pytest.raises(BusinessInputError) as caught:
        parse_strategy_items(capability, raw)
    assert caught.value.code == code


@pytest.mark.parametrize("name", ["reg2reg", "all", "clk_core", "grp:0/a-b.c"])
def test_eco_path_group_preserves_valid_names(name):
    strategy = (("path_group", name),)
    assert parse_strategy_items("eco", [f"path_group={name}"]) == strategy
    assert validate_strategy("eco", strategy) == strategy


@pytest.mark.parametrize(
    "name",
    [
        "reg2reg; exit",
        "clk[0]",
        "$foo",
        " clk",
        "clk ",
        "clk\n",
        "clk\r",
        "clk\t",
        "'clk'",
        '"clk"',
        "{clk}",
        "clk\\",
    ],
)
def test_eco_path_group_rejects_tcl_metacharacters(name):
    with pytest.raises(BusinessInputError) as parsed:
        parse_strategy_items("eco", [f"path_group={name}"])
    with pytest.raises(BusinessInputError) as typed:
        validate_strategy("eco", (("path_group", name),))
    for error in (parsed.value, typed.value):
        assert error.code == "invalid_strategy"
        assert error.path == "$.strategy.path_group"


def test_run_command_records_strategy_in_wire_and_specialist_request(tmp_path):
    strategy = parse_strategy_items("flow", ["objective=wl", "selection=elitist"])
    command = RunCommand(
        tmp_path / "local.json", "gcd", "flow-wl", "flow", strategy=strategy
    ).normalized()
    wire = command.to_wire()
    assert wire["strategy"] == {"objective": "wl", "selection": "elitist"}
    assert command.specialist().strategy_overrides == {
        "objective": "wl",
        "selection": "elitist",
    }
    assert validate_strategy("flow", strategy) == strategy


@pytest.mark.parametrize(
    ("rounds", "candidates", "strategy", "minimum"),
    [
        (1, 1, [], 2),
        (1, 2, [], None),
        (2, 2, [], 3),
        (None, 2, [], 3),
        (2, 2, ["agentic=true"], 3),
        (2, 2, ["agentic=false"], None),
        (2, 1, ["agentic=false"], 2),
        (2, 3, [], None),
    ],
)
def test_flow_candidate_budget_matches_native_batch_rules(
    tmp_path, rounds, candidates, strategy, minimum
):
    command = RunCommand(
        tmp_path / "local.json",
        "gcd",
        "flow",
        "flow",
        rounds=rounds,
        candidates=candidates,
        strategy=parse_strategy_items("flow", strategy),
    )
    if minimum is None:
        assert command.normalized().specialist().candidates == candidates
    else:
        with pytest.raises(
            BusinessInputError, match=f"at least {minimum} candidates"
        ) as error:
            command.normalized()
        assert error.value.path == "$.candidates"


@pytest.mark.parametrize(
    ("rounds", "strategy", "valid"),
    [
        (7, ["drt_every_iter=false"], False),
        (9, ["drt_every_iter=false"], False),
        (None, ["drt_every_iter=false"], True),
        (16, ["drt_every_iter=false"], True),
        (7, ["drt_every_iter=true"], True),
        (7, [], True),
    ],
)
def test_eco_periodic_drt_requires_whole_cycles(tmp_path, rounds, strategy, valid):
    command = RunCommand(
        tmp_path / "local.json",
        "gcd",
        "eco",
        "eco",
        rounds=rounds,
        strategy=parse_strategy_items("eco", strategy),
    )
    if valid:
        assert command.normalized().rounds == (rounds or 8)
    else:
        with pytest.raises(BusinessInputError, match="multiple of 8") as error:
            command.normalized()
        assert error.value.path == "$.rounds"


def test_cli_parses_repeatable_strategy_flags(tmp_path, monkeypatch):
    captured = []

    def fake_run(_deployment, command):
        captured.append(command)
        return 0

    monkeypatch.setattr(cli, "Deployment", lambda _path: object())
    monkeypatch.setattr("chip_evolve.workflow.commands.run_experiment", fake_run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chip-evolve",
            "--config",
            str(tmp_path / "local.json"),
            "run",
            "--design",
            "gcd",
            "--capability",
            "flow",
            "--key",
            "wl-sweep",
            "--strategy",
            "objective=wl",
            "--strategy",
            "selection=elitist",
            "--strategy",
            "num_kill=3",
        ],
    )
    assert cli.main() == 0
    assert captured[0].strategy == (
        ("objective", "wl"),
        ("selection", "elitist"),
        ("num_kill", 3),
    )


def test_flow_strategy_override_updates_cli_and_auto_disables_predictor(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "chip_evolve.workflow.flow.admit_native_profile", unit_native_admission
    )
    d, args, experiment, source, sdc, profile = flow_fixture(tmp_path)
    d.value["designs"]["jpeg-prod"] = d.value["designs"]["jpeg"]
    d.value["professional"]["flow"].update(
        predictor=True,
        extra_args=[
            "--objective",
            "wl",
            "-s",
            "gwtw",
            "--seed",
            "42",
            "--predictor",
            "--fresh",
            "--num-kill",
            "2",
            "--resume",
        ],
    )
    overridden = replace(
        args,
        design="jpeg-prod",
        strategy=parse_strategy_items(
            "flow",
            [
                "objective=combo",
                "selection=elitist",
                "num_kill=3",
                "weight_wl=0.4",
                "weight_ecp=0.6",
                "no_llm=true",
                "fresh=false",
                "max_concurrent_runs=4",
                "seed=99",
            ],
        ),
    )
    with (
        patch("chip_evolve.workflow.flow.flow_source", return_value=source),
        patch("chip_evolve.workflow.flow.tool_profile", return_value=profile),
        patch("chip_evolve.workflow.flow.invoke") as invoke,
        patch(
            "chip_evolve.workflow.flow.collect_flow", return_value={"delivered": True}
        ),
    ):
        run_flow(
            d,
            overridden,
            experiment,
            {"files": {"sdc": str(sdc)}},
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "source.json",
        )
    command, _, env, *_ = invoke.call_args.args
    assert env["CHIP_EVOLVE_DESIGN_ID"] == "jpeg-prod"
    assert command[command.index("-d") + 1] == "jpeg"
    assert command.index("--objective") < command.index("-o")
    assert command[command.index("-o") + 1] == "combo"
    assert [command[i + 1] for i, flag in enumerate(command) if flag == "-s"] == [
        "gwtw",
        "elitist",
    ]
    assert command.index("--num-kill") < command.index("-k")
    assert command[command.index("-k") + 1] == "3"
    assert command[command.index("--weight-wl") + 1] == "0.4"
    assert command[command.index("--weight-ecp") + 1] == "0.6"
    assert command[command.index("--max-concurrent-runs") + 1] == "4"
    assert [command[i + 1] for i, flag in enumerate(command) if flag == "--seed"] == [
        "42",
        "99",
    ]
    assert "-A" in command and "-N" in command and "--resume" in command
    assert {"-P", "--predictor", "-F", "--fresh"}.isdisjoint(command)


def test_flow_rejects_deployment_objective_conflict_with_explicit_predictor(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "chip_evolve.workflow.flow.admit_native_profile", unit_native_admission
    )
    d, args, experiment, source, sdc, profile = flow_fixture(tmp_path)
    d.value["professional"]["flow"]["objective"] = "wl"
    overridden = replace(
        args, strategy=parse_strategy_items("flow", ["predictor=true"])
    )
    with pytest.raises(BusinessInputError) as caught:
        run_flow(
            d,
            overridden,
            experiment,
            {"files": {"sdc": str(sdc)}},
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "source.json",
        )
    assert caught.value.code == "invalid_strategy"
