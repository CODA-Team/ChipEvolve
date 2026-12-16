from pathlib import Path
from unittest.mock import Mock

import pytest

from query_agent.adapters.investigation.store import JsonInvestigationStore
from query_agent.adapters.llm import codex_host
from query_agent.application.investigation import (
    InvestigationPolicyError,
    InvestigationService,
)
from query_agent.domain.investigation import (
    AnalysisRequest,
    FixedScope,
    InvestigationBudget,
    InvestigationDecision,
    InvestigationState,
    InvestigationStatus,
)
from query_agent.interfaces import investigation_cli
from query_agent.interfaces.cli import main


@pytest.fixture
def application(tmp_path: Path) -> InvestigationService:
    def resolve_scope(snapshot_id: str, role: str) -> FixedScope:
        run_id, _, _ = snapshot_id.partition("-")
        return FixedScope(
            snapshot_id=snapshot_id,
            design_id="jpeg",
            run_id=run_id,
            revision_id=run_id,
            stage="finish",
        ).model_copy(update={"role": role})

    return InvestigationService(
        data=Mock(resolve_scope=resolve_scope),
        analysis=Mock(),
        store=JsonInvestigationStore(tmp_path / "investigations"),
        skills=Mock(load=Mock(return_value=[])),
    )


@pytest.mark.parametrize(
    ("runs", "roles"),
    [
        (["runA"], ["subject"] * 3),
        (["runB", "runA"], ["baseline", "candidate"] * 3),
    ],
)
def test_multiview_roles_follow_run_identity(
    application: InvestigationService, runs: list[str], roles: list[str]
) -> None:
    views = ["opendb", "orfs", "opensta"]
    snapshots = [f"{run}-{view}" for view in views for run in runs]
    state = application.create("Compare inputs", snapshots, use_skills=False)

    assert [scope.snapshot_id for scope in state.scopes] == snapshots
    assert [scope.role for scope in state.scopes] == roles


@pytest.mark.parametrize("steps", [None, 25])
def test_cli_persists_investigation_step_budget(
    application: InvestigationService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    steps: int | None,
) -> None:
    monkeypatch.setattr(investigation_cli, "service", Mock(return_value=application))
    argv = [
        "investigate",
        "What changed?",
        "--snapshot",
        "runA-orfs",
        "--state-root",
        str(tmp_path),
    ]
    if steps is not None:
        argv.extend(["--steps", str(steps)])

    assert main(argv) == 0
    state = InvestigationState.model_validate_json(capsys.readouterr().out)
    assert application.store.load(state.investigation_id).budget.max_steps == (
        steps or 12
    )


def test_hosted_cli_stops_actions_at_the_persisted_step_budget(
    application: InvestigationService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    steps = 2
    monkeypatch.setattr(investigation_cli, "service", Mock(return_value=application))
    monkeypatch.setattr(codex_host.shutil, "which", Mock(return_value="codex"))
    decision = tmp_path / "wait.json"
    decision.write_text(
        InvestigationDecision(
            action="wait", reasoning_summary="Wait for work"
        ).model_dump_json()
    )

    def communicate(*args: object, **kwargs: object) -> None:
        checkpoint = next((tmp_path / "investigations").glob("*/state.json"))
        state = InvestigationState.model_validate_json(checkpoint.read_text())
        assert state.budget.max_steps == steps
        act = [
            "act",
            state.investigation_id,
            "--state-root",
            str(tmp_path),
            "--decision",
            str(decision),
        ]
        for _ in range(steps):
            assert main(act) == 0
        assert main(act) == 1
        capsys.readouterr()

    process = Mock(returncode=0, communicate=communicate)
    monkeypatch.setattr(codex_host.subprocess, "Popen", Mock(return_value=process))
    assert (
        main(
            [
                "investigate",
                "What changed?",
                "--snapshot",
                "runA-orfs",
                "--state-root",
                str(tmp_path),
                "--model",
                "codex",
                "--codex-mode",
                "hosted",
                "--steps",
                str(steps),
            ]
        )
        == 1
    )
    state = InvestigationState.model_validate_json(capsys.readouterr().out)
    assert state.status is InvestigationStatus.STOPPED
    assert state.steps_used == steps
    assert state.stop_reason == "step budget exhausted"


def test_investigation_accepts_larger_explicit_resource_budgets() -> None:
    budget = InvestigationBudget(
        max_steps=100,
        max_tool_calls=2000,
        max_analyses=25,
        max_read_bytes=32 << 20,
        max_seconds=14400,
    )
    request = AnalysisRequest(
        snapshot_id="runA-orfs",
        question_to_verify="Inspect long STA path",
        timeout_seconds=1800,
    )
    assert budget.max_steps == 100
    assert budget.max_tool_calls == 2000
    assert budget.max_analyses == 25
    assert budget.max_read_bytes == 32 << 20
    assert budget.max_seconds == 14400
    assert request.timeout_seconds == 1800


def test_cli_bound_stages_are_named_and_persisted(
    application: InvestigationService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def resolve(snapshot_id: str, role: str) -> FixedScope:
        run, stage = snapshot_id.split("-")
        return FixedScope(
            snapshot_id=snapshot_id,
            design_id="d",
            run_id=run,
            revision_id="r",
            stage=stage,
        )

    monkeypatch.setattr(application.data, "resolve_scope", resolve)
    monkeypatch.setattr(investigation_cli, "service", Mock(return_value=application))
    assert (
        main(
            [
                "investigate",
                "How many changes?",
                "--snapshot",
                "a-finish",
                "--snapshot",
                "a-place",
                "--baseline",
                "place",
                "--current",
                "finish",
                "--state-root",
                str(tmp_path),
            ]
        )
        == 0
    )
    state = InvestigationState.model_validate_json(capsys.readouterr().out)
    assert [s.role for s in application.store.load(state.investigation_id).scopes] == [
        "candidate",
        "baseline",
    ]
    assert (
        application.create("Question", ["a-place"], current="place").scopes[0].role
        == "candidate"
    )
    for a, b in (
        ("place", "place"),
        ("other", "finish"),
        (None, "finish"),
        ("place", None),
    ):
        with pytest.raises(InvestigationPolicyError):
            application.create(
                "Question", ["a-place", "a-finish"], current=a, baseline=b
            )
    with pytest.raises(InvestigationPolicyError):
        application.create(
            "Question", ["a-place", "b-finish"], current="finish", baseline="place"
        )


def test_copy_measurements_restricted_to_final_answers() -> None:
    with pytest.raises(ValueError, match="only valid on an answer"):
        InvestigationDecision(
            action="pause",
            reasoning_summary="Need another run",
            stop_reason="Missing input",
            measurements_from="ev-1",
        )


def test_evidence_hash_bytes_exclude_nonfinite_values() -> None:
    from query_agent.domain.evidence import evidence_bytes

    assert evidence_bytes({"text": "测试"}) == '{\n  "text": "测试"\n}'.encode()
    with pytest.raises(ValueError):
        evidence_bytes({"WS": float("inf")})
