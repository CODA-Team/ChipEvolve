"""Query receives the real acceptance criteria alongside measured design facts."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from eda_toolkits.objectives import condition_id, objective_id

from chip_evolve.core.config import read, write
from chip_evolve.core.contracts import BusinessInputError
from chip_evolve.workflow.diagnosis import diagnose
from tests.test_adoption_consistency import frame_at
from tests.test_local_business import deployment


def inputs(tmp_path):
    d = deployment(tmp_path)
    d.value.update(query_python="query-python", data_url="http://localhost:2")
    source = frame_at(tmp_path, "reference")
    frame = read(source)
    objective = read(frame["objective"])
    objective["reference_run_id"] = "reference"
    objective["conditions"]["units"] = {"power": "W", "area": "um^2", "time": "ns"}
    objective["objective_id"] = objective_id(objective)
    write(Path(frame["objective"]), objective)
    d.value["designs"]["gcd"].update(
        sdc=objective["conditions"]["sdc"]["path"],
        libraries=[dict(row) for row in objective["conditions"]["libraries"]],
    )
    frame.update(
        objective_id=objective["objective_id"],
        condition_id=condition_id(objective),
        snapshot_ids={"opendb": "db", "orfs": "metrics", "opensta": "timing"},
    )
    write(source, frame)
    return d, source, objective


def backend(monkeypatch, questions, *, expected_analyses=2, settings=None, facts=True):
    monkeypatch.setattr(
        "chip_evolve.workflow.diagnosis.require_codex", lambda: "/test/codex"
    )
    monkeypatch.setattr(
        "chip_evolve.facts.stage_facts.ensure_stage_facts", lambda *a: None
    )
    monkeypatch.setattr(
        "chip_evolve.workflow.diagnosis.scoped_analysis_references", lambda *a: []
    )

    def run(command, **kwargs):
        if "investigate" in command:
            assert command[command.index("--max-analyses") + 1] == str(
                expected_analyses
            )
            expected_settings = {
                "--max-tool-calls": "128",
                "--max-read-bytes": "1048576",
                "--model": "codex",
                "--codex-mode": "hosted",
                **(settings or {}),
            }
            for flag, value in expected_settings.items():
                assert command[command.index(flag) + 1] == value
            questions.append(command[command.index("investigate") + 1])
            state = {
                "scopes": [{"design_id": "gcd", "run_id": "reference"}],
                "answer": "Measured facts and supplied acceptance criteria",
                "evidence": ["measured-evidence"],
                "investigation_id": "query",
            }
            return SimpleNamespace(returncode=0, stdout=json.dumps(state), stderr="")
        target = Path(command[command.index("--package-output") + 1])
        scope = {
            "design_id": "gcd",
            "run_id": "reference",
            "snapshot_id": "db",
        }
        write(
            target,
            {
                "schema_version": "chip-evolve.design-context.v1",
                "context_id": "query-context",
                "scope": scope,
                "summary": "Measured facts and acceptance criteria",
                "confirmed_facts": [
                    {"text": "Setup timing is met", "evidence_ids": ["setup-timing"]}
                ]
                if facts
                else [],
                "evidence": [
                    {
                        "evidence_id": "setup-timing",
                        "scope": scope,
                        "locator": {"uri": "artifact://timing/summary.json"},
                        "source_hash": "a" * 64,
                    }
                ],
                "hypotheses": ["Buffer resizing may reduce leakage"],
                "limitations": [],
            },
        )
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")

    monkeypatch.setattr("chip_evolve.workflow.diagnosis.subprocess.run", run)


def test_diagnosis_requires_codex_before_materializing_facts(tmp_path, monkeypatch):
    d, source, _ = inputs(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "no-programs"))

    def unexpected(*args):
        pytest.fail("missing Codex reached fact materialization")

    monkeypatch.setattr("chip_evolve.facts.design_facts.ensure", unexpected)
    with pytest.raises(BusinessInputError, match="missing_executable") as error:
        diagnose(d, source, "Explain this design", 60, 4)
    assert "codex login" in str(error.value)
    assert not (source.parent / "query").exists()


def test_query_gets_complete_frozen_limits_and_conditions(tmp_path, monkeypatch):
    d, source, objective = inputs(tmp_path)
    questions = []
    backend(monkeypatch, questions)
    receipt = diagnose(d, source, "Explain this design", 60, 4)
    prompt = questions[0]
    start = prompt.index("{", prompt.index("<platform_shared_objective>"))
    supplied, _ = json.JSONDecoder().raw_decode(prompt[start:])
    assert supplied["constraints"] == objective["constraints"]
    assert supplied["conditions"] == objective["conditions"]
    assert supplied["objective_id"] == objective["objective_id"]
    assert "Native TimingECOAgent is dispatched separately by ChipEvolve" in prompt
    assert "built-in per-cell buffer_eco receiver" in prompt
    assert "Never invent cell/master permissions" in prompt
    assert receipt["identity_bindings"]["source"]["run_id"] == "reference"


def test_query_can_request_a_bounded_supplement(tmp_path, monkeypatch):
    d, source, _ = inputs(tmp_path)
    questions = []
    backend(monkeypatch, questions, expected_analyses=1)
    diagnose(d, source, "Obtain more complete timing paths", 60, 4, analyses=1)
    assert questions[0].startswith("Obtain more complete timing paths")


def test_query_cli_defaults_and_deployment_overrides(tmp_path, monkeypatch):
    import sys

    from chip_evolve.workflow import cli

    d, source, _ = inputs(tmp_path)
    d.value["query"] = {
        "max_tool_calls": 192,
        "max_read_bytes": 2097152,
        "model": "flash",
        "codex_mode": "turns",
    }
    backend(
        monkeypatch,
        [],
        settings={
            "--max-tool-calls": "192",
            "--max-read-bytes": "2097152",
            "--model": "flash",
            "--codex-mode": "turns",
            "--steps": "12",
            "--max-seconds": "600",
        },
    )
    monkeypatch.setattr(cli, "Deployment", lambda _path: d)
    monkeypatch.setattr(
        sys,
        "argv",
        ["chip-evolve", "--config", str(d.path), "diagnose", "--result", str(source)],
    )
    assert cli.main() == 0


def test_query_hypothesis_only_export_fails_before_publishing_receipt(
    tmp_path, monkeypatch
):
    d, source, _ = inputs(tmp_path)
    backend(monkeypatch, [], facts=False)
    with pytest.raises(BusinessInputError, match="actual supported facts required"):
        diagnose(d, source, "Explain this design", 60)
    assert not (source.parent / "diagnosis.json").exists()


@pytest.mark.parametrize("field", ["objective_id", "condition_id", "design_id"])
def test_mismatched_goal_binding_is_rejected_before_model(tmp_path, monkeypatch, field):
    d, source, _ = inputs(tmp_path)
    frame = read(source)
    frame[field] = "different"
    write(source, frame)
    questions = []
    backend(monkeypatch, questions)
    with pytest.raises(ValueError, match="objective"):
        diagnose(d, source, "Explain this design", 60, 4)
    assert not questions


@pytest.mark.parametrize(
    "returncode,valid_json,expect_reason",
    [(1, True, True), (2, True, True), (1, False, False), (3, True, False)],
)
def test_query_failure_includes_native_reason_and_trace(
    tmp_path, monkeypatch, returncode, valid_json, expect_reason
):
    d, source, _ = inputs(tmp_path)
    monkeypatch.setattr(
        "chip_evolve.workflow.diagnosis.require_codex", lambda: "/test/codex"
    )
    monkeypatch.setattr(
        "chip_evolve.facts.stage_facts.ensure_stage_facts", lambda *a: None
    )
    monkeypatch.setattr(
        "chip_evolve.workflow.diagnosis.scoped_analysis_references", lambda *a: []
    )
    reason = (
        "Selected model is at capacity; exit_code=1; trace=/runtime/host-traces/abc"
    )
    state = {
        "status": "stopped",
        "scopes": [{"design_id": "gcd", "run_id": "reference"}],
        "answer": None,
        "evidence": [],
        "stop_reason": reason,
    }
    stdout = json.dumps(state) if valid_json else "Query could not start"
    monkeypatch.setattr(
        "chip_evolve.workflow.diagnosis.subprocess.run",
        lambda *a, **k: SimpleNamespace(
            returncode=returncode, stdout=stdout, stderr=""
        ),
    )
    expected = (
        "Selected model is at capacity"
        if expect_reason
        else "Query investigation failed"
    )
    with pytest.raises(RuntimeError, match=expected) as caught:
        diagnose(d, source, "Explain this design", 60, 4)
    assert (reason in str(caught.value)) is expect_reason
    assert "inspect" in str(caught.value).lower()
    assert (source.parent / "query/driver.stdout").read_text() == stdout
