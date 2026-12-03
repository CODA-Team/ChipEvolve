"""Query receives the real acceptance criteria alongside measured design facts."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from eda_toolkits.objectives import condition_id, objective_id

from tests.test_adoption_consistency import frame_at
from tests.test_local_business import deployment
from chip_evolve.core.config import read, write
from chip_evolve.core.contracts import BusinessInputError
from chip_evolve.workflow.diagnosis import diagnose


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


def backend(monkeypatch, questions, *, expected_analyses=0):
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
            questions.append(command[command.index("investigate") + 1])
            state = {
                "scopes": [{"design_id": "gcd", "run_id": "reference"}],
                "answer": "Measured facts and supplied acceptance criteria",
                "evidence": ["measured-evidence"],
                "investigation_id": "query",
            }
            return SimpleNamespace(returncode=0, stdout=json.dumps(state), stderr="")
        target = Path(command[command.index("--package-output") + 1])
        write(
            target,
            {
                "context_id": "query-context",
                "summary": "Measured facts and acceptance criteria",
                "confirmed_facts": [],
                "hypotheses": [],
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


def test_query_failure_includes_native_reason_and_trace(tmp_path, monkeypatch):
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
        "scopes": [{"design_id": "gcd", "run_id": "reference"}],
        "answer": None,
        "evidence": [],
        "stop_reason": reason,
    }
    monkeypatch.setattr(
        "chip_evolve.workflow.diagnosis.subprocess.run",
        lambda *a, **k: SimpleNamespace(
            returncode=2, stdout=json.dumps(state), stderr=""
        ),
    )
    with pytest.raises(RuntimeError, match="Selected model is at capacity") as caught:
        diagnose(d, source, "Explain this design", 60, 4)
    assert reason in str(caught.value)
    assert "inspect" in str(caught.value)
