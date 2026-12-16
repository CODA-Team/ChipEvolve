"""Exercise evidence loss, immutable scopes and recovery of a real effect intent."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import ClassVar, Literal
from unittest.mock import Mock

import pytest
from eda_ai_client import EdaAiClient, EdaAiError
from eda_toolkits.inputs import SnapshotExecutionClient

from query_agent.adapters.investigation.analysis import ToolkitAnalysis
from query_agent.adapters.investigation.data import ScopedDataReads
from query_agent.adapters.investigation.scope import bind_run
from query_agent.adapters.investigation.skills import InstalledInvestigationSkills
from query_agent.adapters.investigation.store import (
    ConcurrentInvestigationUpdate,
    JsonInvestigationStore,
)
from query_agent.application.investigation import (
    InvestigationBudgetExceeded,
    InvestigationPolicyError,
    InvestigationService,
    collect_sources,
)
from query_agent.application.investigation_context import compact
from query_agent.application.professional import professional_context
from query_agent.domain.evidence import (
    Evidence,
    EvidenceLevel,
    EvidenceLocator,
    EvidenceProvenance,
    EvidenceScope,
    EvidenceSourceKind,
    EvidenceStatus,
    JsonValue,
)
from query_agent.domain.investigation import (
    AnalysisRequest,
    AnalysisTicket,
    AnswerClaim,
    FixedScope,
    HandoffRequest,
    InvestigationAnswer,
    InvestigationBackground,
    InvestigationBudget,
    InvestigationDecision,
    InvestigationStatus,
    OperationArgument,
    ReadOperation,
)
from query_agent.domain.professional import ProfessionalContext
from query_agent.interfaces import investigation_cli
from query_agent.interfaces.cli import main
from query_agent.ports.llm import OutputModel


def scope(sid: str = "s") -> FixedScope:
    return FixedScope(
        snapshot_id=sid,
        design_id="gcd",
        run_id="run-" + sid,
        revision_id="revision-" + sid,
        stage="finish",
    )


class Wire(BaseHTTPRequestHandler):
    calls: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        type(self).calls.append(self.path)
        status = self.path.rsplit("/", 1)[-1]
        reported = scope().model_dump(
            exclude={"role", "parent_snapshot_id", "fact_domains"}
        )
        envelope: dict[str, JsonValue] = {
            "status": status if status != "wrong-revision" else "available",
            "scope": reported,
            "data": {
                "timing_paths": [{"slack": -0.1616, "unit": "ns"}],
                "count": 38,
                "returned": 1,
                "next_offset": 1,
            },
            "evidence": [],
            "missing": [],
        }
        if status == "wrong-revision":
            reported["revision_id"] = "other"
        payload = json.dumps(envelope).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def reader(tmp_path: Path) -> Iterator[ScopedDataReads]:
    Wire.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Wire)
    thread = Thread(target=server.serve_forever)
    thread.start()
    yield ScopedDataReads(
        EdaAiClient(f"http://127.0.0.1:{server.server_port}"), tmp_path / "evidence"
    )
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("truncated", EvidenceStatus.PARTIAL),
        ("available", EvidenceStatus.SUFFICIENT),
        ("partial", EvidenceStatus.PARTIAL),
        ("unavailable", EvidenceStatus.INSUFFICIENT),
        ("incomparable", EvidenceStatus.CONFLICTING),
        ("unknown-future-state", EvidenceStatus.INSUFFICIENT),
    ],
)
def test_wire_coverage_preserves_observations_without_completeness(
    reader: ScopedDataReads,
    status: str,
    expected: EvidenceStatus,
) -> None:
    item = reader.read(
        ReadOperation(path="/snapshots/s/" + status, purpose="test coverage"), [scope()]
    )
    assert item.status == expected
    assert isinstance(item.content, dict)
    assert item.content["data"] == {
        "timing_paths": [{"slack": -0.1616, "unit": "ns"}],
        "count": 38,
        "returned": 1,
        "next_offset": 1,
    }
    persisted = reader.evidence_root / (item.evidence_id + ".json")
    assert json.loads(persisted.read_text()) == item.content


def test_source_deduplication_keeps_original_excerpt_and_locator() -> None:
    ref: dict[str, JsonValue] = {
        "artifact_id": "art-native",
        "sha256": "a" * 64,
        "logical_path": "timing_report.json",
        "run_id": "run-s",
    }
    excerpt: dict[str, JsonValue] = {
        "artifact_id": "art-native",
        "sha256": "a" * 64,
        "text": "slack -0.1616 ns",
        "offset": 1024,
        "bytes_read": 17,
        "truncated": True,
        "next_offset": 1041,
    }
    original: dict[str, JsonValue] = {"source": ref, "excerpt": excerpt}
    preview = compact(original)
    assert isinstance(preview, dict) and isinstance(preview["excerpt"], dict)
    assert preview["excerpt"]["text"] == "slack -0.1616 ns"
    assert preview["excerpt"]["offset"] == 1024
    assert preview["excerpt"]["next_offset"] == 1041
    sources: dict[str, JsonValue] = {}
    collect_sources(original, sources)
    assert sources["art-native"] == ref
    assert original["excerpt"] == excerpt


@pytest.mark.parametrize(
    "path",
    [
        "/snapshots/other/summary",
        "/snapshots/s/analyses/timing",
        "/snapshots/s/native-queries",
        "/snapshots/s/compare/other/metrics",
        "https://elsewhere/snapshots/s/summary",
        "/snapshots/s/summary?run=other",
        "/snapshots/s/facts;unscoped",
    ],
)
def test_illegal_reads_never_reach_transport(
    reader: ScopedDataReads, path: str
) -> None:
    with pytest.raises(ValueError):
        reader.read(ReadOperation(path=path, purpose="boundary check"), [scope()])
    assert not Wire.calls


def test_same_snapshot_id_with_foreign_revision_is_rejected(
    reader: ScopedDataReads,
) -> None:
    with pytest.raises(ValueError, match="revision_id"):
        reader.read(
            ReadOperation(path="/snapshots/s/wrong-revision", purpose="scope check"),
            [scope()],
        )


class Data:
    def set_timeout(self, seconds: float) -> None:
        assert seconds > 0

    def resolve_scope(self, snapshot_id: str, role: str) -> FixedScope:
        return scope(snapshot_id).model_copy(update={"role": role})

    def read(self, operation: ReadOperation, scopes: list[FixedScope]) -> Evidence:
        return Evidence(
            evidence_id="ev-page",
            source_kind=EvidenceSourceKind.DESIGN_DATA,
            content={"slack": -0.1616, "coverage": "one sorted stored path"},
            scope=EvidenceScope(
                **scopes[0].model_dump(
                    exclude={"role", "parent_snapshot_id", "fact_domains"}
                )
            ),
            locator=EvidenceLocator(uri="http://df" + operation.path),
            provenance=EvidenceProvenance(
                provider="contract-test",
                retrieved_at=datetime.now(UTC),
                source_hash="a" * 64,
            ),
            status=EvidenceStatus.PARTIAL,
        )


class Analysis:
    def __init__(self) -> None:
        self.requests: list[AnalysisRequest] = []
        self.fail_after_submit = True
        self.cancelled: list[str] = []

    def set_timeout(self, seconds: float) -> None:
        assert seconds > 0

    def submit(
        self, request: AnalysisRequest, scopes: list[FixedScope]
    ) -> AnalysisTicket:
        self.requests.append(request)
        if self.fail_after_submit:
            self.fail_after_submit = False
            raise RuntimeError("connection lost after EF accepted effect")
        return AnalysisTicket(
            run_id="run-existing",
            snapshot_id="supplement",
            parent_snapshot_id="s",
            request=request,
            status="succeeded",
        )

    def poll(
        self, ticket: AnalysisTicket, parent_scope: FixedScope
    ) -> tuple[AnalysisTicket, FixedScope | None]:
        return ticket, scope("supplement").model_copy(
            update={
                "role": "supplement",
                "parent_snapshot_id": parent_scope.snapshot_id,
            }
        )

    def cancel(self, ticket: AnalysisTicket) -> AnalysisTicket:
        self.cancelled.append(ticket.run_id)
        return ticket.model_copy(update={"status": "cancelled"})


def service(tmp_path: Path) -> tuple[InvestigationService, Analysis]:
    analysis = Analysis()
    return InvestigationService(
        data=Data(),
        analysis=analysis,
        store=JsonInvestigationStore(tmp_path),
        skills=InstalledInvestigationSkills(),
    ), analysis


def test_model_handoff_cannot_manufacture_operator_permissions(tmp_path: Path) -> None:
    app, analysis = service(tmp_path)
    state = app.create("prepare a bounded ECO", ["s"])
    before = state.revision
    with pytest.raises(InvestigationPolicyError, match="operator-granted"):
        app.apply(
            state,
            InvestigationDecision(
                action="handoff",
                reasoning_summary="request downstream work",
                handoff=HandoffRequest(
                    snapshot_id="s", role="eco", objective="check setup and hold"
                ),
                answer=InvestigationAnswer(
                    summary="Fixed data missing", outcome="insufficient"
                ),
            ),
        )
    assert (
        state.revision == before
        and not analysis.requests
        and not state.handoff_packages
    )


class Inputs(Data):
    def read(self, operation: ReadOperation, scopes: list[FixedScope]) -> Evidence:
        evidence = super().read(operation, scopes)
        if operation.purpose.startswith("freeze original input"):
            return evidence.model_copy(
                update={
                    "evidence_id": "ev-inputs",
                    "content": {
                        "data": {
                            "snapshot": {
                                "source_artifacts": [
                                    {
                                        "category": kind,
                                        "logical_path": kind + ".bin",
                                        "artifact_id": "art-" + kind,
                                        "run_id": "run-s",
                                        "sha256": "a" * 64,
                                        "size_bytes": 10,
                                    }
                                    for kind in (
                                        "raw_design_database",
                                        "raw_constraints",
                                        "raw_library",
                                    )
                                ]
                            }
                        }
                    },
                }
            )
        return evidence


def test_handoff_action_builds_persistent_package_without_dispatch(
    tmp_path: Path,
) -> None:
    from query_agent.domain.handoff import BufferPermission, HandoffPackage

    app, analysis = service(tmp_path)
    app.data = Inputs()
    permission = BufferPermission(
        instance="buf", original_master="BUF_X1", allowed_masters=["BUF_X2"]
    )
    app.handoff_permissions = {"s": [permission]}
    state = app.create("prepare a bounded ECO", ["s"])
    app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="check observed setup",
            reads=[
                ReadOperation(path="/snapshots/s/timing-paths", purpose="check setup")
            ],
        ),
    )
    app.apply(
        state,
        InvestigationDecision(
            action="handoff",
            reasoning_summary="deliver measured issue and bounded next task",
            handoff=HandoffRequest(
                snapshot_id="s",
                role="eco",
                objective=(
                    "measure whether the allowed buffer resize improves setup "
                    "without a hold regression"
                ),
            ),
            answer=InvestigationAnswer(
                summary="Stored setup slack is -0.1616 ns; a resize is untested",
                outcome="partial",
                claims=[
                    AnswerClaim(
                        text="Observed setup slack is -0.1616 ns",
                        evidence_ids=["ev-page"],
                        kind="fact",
                        certainty="observed",
                    )
                ],
            ),
        ),
    )
    restored = app.store.load(state.investigation_id)
    package = HandoffPackage.model_validate(restored.handoff_packages[0])
    assert package.buffer_permissions == [permission]
    assert package.budget.max_experiments == 1
    assert package.scope == state.scopes[0]
    assert restored.status == InvestigationStatus.PAUSED
    assert (
        restored.operations[-1].kind == "handoff_export"
        and restored.operations[-1].status == "prepared"
    )
    assert len(package.fixed_inputs) == 3 and not analysis.requests


def setup_read() -> InvestigationDecision:
    return InvestigationDecision(
        action="read",
        reasoning_summary="Retrieve stored setup evidence",
        reads=[ReadOperation(path="/snapshots/s/timing-paths", purpose="check setup")],
    )


def setup_answer() -> InvestigationDecision:
    return InvestigationDecision(
        action="answer",
        reasoning_summary="Report the observed setup slack",
        answer=InvestigationAnswer(
            summary="Stored setup slack is -0.1616 ns",
            outcome="answered",
            claims=[
                AnswerClaim(
                    text="Observed setup slack is -0.1616 ns",
                    evidence_ids=["ev-page"],
                    kind="fact",
                    certainty="supported",
                )
            ],
        ),
    )


def test_professional_export_after_answer_on_last_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = service(tmp_path)
    app.data = Inputs()
    state = app.create(
        "What is setup slack?", ["s"], budget=InvestigationBudget(max_steps=2)
    )
    app.apply(state, setup_read())
    app.apply(state, setup_answer())
    assert state.status == InvestigationStatus.ANSWERED
    assert state.steps_used == state.budget.max_steps == 2

    monkeypatch.setattr(investigation_cli, "service", Mock(return_value=app))
    output = tmp_path / "context.json"
    assert (
        main(
            [
                "export-professional-context",
                state.investigation_id,
                "--state-root",
                str(tmp_path),
                "--snapshot",
                "s",
                "--objective",
                "Review setup timing",
                "--package-output",
                str(output),
            ]
        )
        == 0
    )
    context = ProfessionalContext.model_validate_json(output.read_text())
    assert context.summary == "Stored setup slack is -0.1616 ns"
    assert [ref.evidence_id for ref in context.evidence] == ["ev-page"]
    restored = app.store.load(state.investigation_id)
    assert restored.status == InvestigationStatus.ANSWERED
    assert restored.steps_used == 2
    assert restored.tool_calls_used == state.tool_calls_used + 1
    assert restored.read_bytes_used > state.read_bytes_used


@pytest.mark.parametrize("certainty", ["observed", "supported"])
@pytest.mark.parametrize("same_run", [True, False])
def test_definite_causal_claim_requires_distinct_runs(
    tmp_path: Path,
    certainty: Literal["observed", "supported"],
    same_run: bool,
) -> None:
    class ExperimentData(Data):
        def resolve_scope(self, snapshot_id: str, role: str) -> FixedScope:
            return (
                super()
                .resolve_scope(snapshot_id, role)
                .model_copy(update={"run_id": snapshot_id.split("-", 1)[0]})
            )

        def read(self, operation: ReadOperation, scopes: list[FixedScope]) -> Evidence:
            fixed = next(
                scope
                for scope in scopes
                if scope.snapshot_id == operation.path.split("/")[2]
            )
            return (
                super()
                .read(operation, [fixed])
                .model_copy(
                    update={
                        "evidence_id": fixed.snapshot_id,
                        "level": EvidenceLevel.DIRECT_EXCERPT,
                    }
                )
            )

    app, _ = service(tmp_path)
    app.data = ExperimentData()
    snapshots = ["first-opendb", "first-opensta" if same_run else "second-opensta"]
    state = app.create("Which constraint changed the path delay?", snapshots)
    app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="Retrieve original timing evidence",
            reads=[
                ReadOperation(
                    path=f"/snapshots/{sid}/sources/report/excerpt",
                    purpose="inspect report",
                )
                for sid in snapshots
            ],
        ),
    )
    decision = InvestigationDecision(
        action="answer",
        reasoning_summary="Compare original timing evidence",
        answer=InvestigationAnswer(
            summary="The changed clock constraint caused the timing difference.",
            outcome="answered",
            claims=[
                AnswerClaim(
                    text="The changed clock constraint caused the timing difference.",
                    kind="causal",
                    certainty=certainty,
                    evidence_ids=snapshots,
                )
            ],
        ),
    )
    if same_run:
        with pytest.raises(InvestigationPolicyError, match="distinct experiment runs"):
            app.apply(state, decision)
    else:
        assert app.apply(state, decision).status == InvestigationStatus.ANSWERED


def test_failed_supplement_preserves_supported_professional_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = service(tmp_path)
    app.data = Inputs()
    client = EdaAiClient("http://df")
    execution = Mock(spec=SnapshotExecutionClient, base_url="http://ef")
    execution.run.return_value = {"status": "failed"}
    execution.logs.return_value = {"stderr": "STA failed"}
    analysis = ToolkitAnalysis(
        client, execution, ScopedDataReads(client, tmp_path / "evidence")
    )
    request = AnalysisRequest(snapshot_id="s", question_to_verify="Check setup again")
    monkeypatch.setattr(
        analysis,
        "submit",
        Mock(
            return_value=AnalysisTicket(
                run_id="run-sta",
                snapshot_id="failed-supplement",
                parent_snapshot_id="s",
                request=request,
                status="running",
            )
        ),
    )
    app.analysis = analysis
    state = app.create("What is setup slack?", ["s"])
    app.apply(
        state,
        InvestigationDecision(
            action="analyze",
            reasoning_summary="Try supplemental STA",
            analysis=request,
        ),
    )
    app.poll(state)
    failure = state.pending_analyses[0].failure_evidence
    assert failure is not None and failure.scope.design_id == state.scopes[0].design_id
    assert failure in state.evidence
    app.apply(state, setup_read())
    app.apply(state, setup_answer())

    package = app.export_handoff(
        state,
        snapshot_id="s",
        role="code",
        objective="Review setup timing",
        permissions=[],
    )
    packet = professional_context(state, package)
    assert [ref.evidence_id for ref in packet.evidence] == ["ev-page"]
    assert all(ref.scope.design_id == "gcd" for ref in packet.evidence)


@pytest.mark.parametrize("hosted", [False, True])
def test_explicit_resume_clears_current_pause_but_preserves_history(
    tmp_path: Path, hosted: bool
) -> None:
    app, _ = service(tmp_path)
    state = app.create("resume an interrupted investigation", ["s"])
    app.apply(
        state,
        InvestigationDecision(
            action="pause",
            reasoning_summary="transient interruption",
            stop_reason="provider schema failed",
        ),
    )
    prior_revision = state.revision
    prior_calls = state.tool_calls_used
    if hosted:
        resumed = app.begin_host_session(app.store.load(state.investigation_id))
    else:

        class Model:
            def set_timeout(self, seconds: float) -> None:
                assert seconds > 0

            def complete(
                self, prompt: str, response_model: type[OutputModel]
            ) -> OutputModel:
                assert '"status": "active"' in prompt
                assert '"stop_reason": null' in prompt
                return response_model.model_validate(
                    {
                        "action": "stop",
                        "reasoning_summary": "new session evaluated remaining evidence",
                        "stop_reason": "no further data available",
                    }
                )

        app.model = Model()
        resumed = app.run(state.investigation_id)
    assert resumed.scopes == state.scopes
    assert resumed.tool_calls_used == prior_calls
    assert resumed.operations[-1].kind == "resume"
    assert (
        resumed.operations[-1].request["previous_stop_reason"]
        == "provider schema failed"
    )
    history = json.loads(
        (
            tmp_path / state.investigation_id / "history" / f"{prior_revision:06d}.json"
        ).read_text()
    )
    assert (
        history["status"] == "paused"
        and history["stop_reason"] == "provider schema failed"
    )
    assert resumed.stop_reason != "provider schema failed"


def test_resume_replays_same_effect_identity_without_spending_another_analysis(
    tmp_path: Path,
) -> None:
    app, analysis = service(tmp_path)
    state = app.create("missing endpoint detail", ["s"])
    app.apply(
        state,
        InvestigationDecision(
            action="analyze",
            reasoning_summary="Verify endpoint with native STA",
            analysis=AnalysisRequest(
                snapshot_id="s", question_to_verify="endpoint slack"
            ),
        ),
    )
    assert state.status == InvestigationStatus.PAUSED
    assert state.operations[-1].status == "planned"
    restored = app.store.load(state.investigation_id)
    app.poll(restored)
    assert analysis.requests[0] == analysis.requests[1]
    assert analysis.requests[0].request_id and analysis.requests[0].created_at
    assert restored.analyses_used == 1 and restored.tool_calls_used == 2
    assert restored.pending_analyses[0].status == "imported"
    assert restored.scopes[-1].parent_snapshot_id == "s"
    assert len(restored.pending_analyses) == 1
    app.poll(restored)
    assert len(analysis.requests) == 2
    assert len(restored.scopes) == 2


def test_resume_cannot_change_candidate_scope_or_append_unimported_scope(
    tmp_path: Path,
) -> None:
    app, _ = service(tmp_path)
    state = app.create("compare", ["s", "candidate"])
    altered = state.model_copy(deep=True)
    altered.scopes[1] = scope("different")
    with pytest.raises(ValueError, match="fixed scopes"):
        app.store.save(altered, state.revision)
    altered = state.model_copy(deep=True)
    altered.scopes.append(scope("invented"))
    with pytest.raises(ValueError, match="imported analysis"):
        app.store.save(altered, state.revision)


def test_stale_host_revision_cannot_overwrite_new_checkpoint(tmp_path: Path) -> None:
    app, _ = service(tmp_path)
    state = app.create("compare", ["s"])
    stale = app.store.load(state.investigation_id)
    app.store.save(state, state.revision)
    with pytest.raises(ConcurrentInvestigationUpdate):
        app.store.save(stale, stale.revision)


def test_partial_page_supports_observed_fact_and_original_source_reaches_model(
    tmp_path: Path,
) -> None:
    app, _ = service(tmp_path)
    state = app.create("worst stored path", ["s"])
    app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="Read STA",
            reads=[
                ReadOperation(
                    path="/snapshots/s/timing-paths", purpose="worst stored path"
                )
            ],
        ),
    )
    assert "Runtime skills:" in app.context(state)
    assert len(state.skills) == 4
    assert all(skill.content in app.context(state) for skill in state.skills)
    app.apply(
        state,
        InvestigationDecision(
            action="answer",
            reasoning_summary="Report coverage",
            answer=InvestigationAnswer(
                summary="Worst stored path slack is -0.1616 ns",
                outcome="answered",
                claims=[
                    AnswerClaim(
                        text="Observed slack is -0.1616 ns",
                        evidence_ids=["ev-page"],
                        kind="fact",
                        certainty="observed",
                    )
                ],
                missing_evidence=["complete native path universe"],
            ),
        ),
    )
    assert state.status == InvestigationStatus.ANSWERED
    revision = state.revision
    app.poll(state)
    assert state.status == InvestigationStatus.ANSWERED and state.revision == revision


def test_unsupported_cause_and_foreign_analysis_are_rejected_before_effect(
    tmp_path: Path,
) -> None:
    app, analysis = service(tmp_path)
    state = app.create("why worse?", ["s"])
    with pytest.raises(InvestigationPolicyError, match="retrieved evidence"):
        app.apply(
            state,
            InvestigationDecision(
                action="answer",
                reasoning_summary="guess",
                answer=InvestigationAnswer(
                    summary="Cell changes caused it",
                    outcome="answered",
                    claims=[
                        AnswerClaim(
                            text="It is caused by cells",
                            evidence_ids=[],
                            kind="causal",
                            certainty="supported",
                        )
                    ],
                ),
            ),
        )
    with pytest.raises(InvestigationPolicyError, match="fixed snapshot"):
        app.apply(
            state,
            InvestigationDecision(
                action="analyze",
                reasoning_summary="guess",
                analysis=AnalysisRequest(
                    snapshot_id="other", question_to_verify="wrong"
                ),
            ),
        )
    assert not analysis.requests and not state.operations


def test_time_budget_prevents_new_native_effect(tmp_path: Path) -> None:
    app, analysis = service(tmp_path)
    state = app.create("why?", ["s"], budget=InvestigationBudget(max_seconds=1))
    state.active_seconds = 1
    with pytest.raises(InvestigationBudgetExceeded):
        app.apply(
            state,
            InvestigationDecision(
                action="analyze",
                reasoning_summary="verify",
                analysis=AnalysisRequest(snapshot_id="s", question_to_verify="STA"),
            ),
        )
    assert not analysis.requests


def test_explicit_stop_cancels_only_its_own_pending_analysis(tmp_path: Path) -> None:
    app, analysis = service(tmp_path)
    analysis.fail_after_submit = False
    state = app.create("STA", ["s"])
    app.apply(
        state,
        InvestigationDecision(
            action="analyze",
            reasoning_summary="need endpoint timing",
            analysis=AnalysisRequest(
                snapshot_id="s", question_to_verify="endpoint timing"
            ),
        ),
    )
    app.apply(
        state,
        InvestigationDecision(
            action="stop",
            reasoning_summary="user stopped work",
            stop_reason="user stop",
        ),
    )
    assert state.status == InvestigationStatus.STOPPED
    assert analysis.cancelled == ["run-existing"]
    assert state.pending_analyses[0].status == "cancelled"
    assert state.operations[-1].kind == "cancel"


def test_native_deadline_is_clamped_to_remaining_investigation_budget(
    tmp_path: Path,
) -> None:
    app, analysis = service(tmp_path)
    state = app.create("STA", ["s"], budget=InvestigationBudget(max_seconds=20))
    state.active_seconds = 10
    app.apply(
        state,
        InvestigationDecision(
            action="analyze",
            reasoning_summary="need endpoint timing",
            analysis=AnalysisRequest(
                snapshot_id="s",
                question_to_verify="endpoint timing",
                timeout_seconds=120,
            ),
        ),
    )
    assert 1 <= analysis.requests[0].timeout_seconds <= 10


def test_host_delta_does_not_replay_prior_evidence_or_skills(tmp_path: Path) -> None:
    app, _ = service(tmp_path)
    state = app.create("why?", ["s"])
    read = InvestigationDecision(
        action="read",
        reasoning_summary="read a fact",
        reads=[ReadOperation(path="/snapshots/s/timing-paths", purpose="STA")],
    )
    app.apply(state, read)
    state.evidence[0] = state.evidence[0].model_copy(
        update={"content": {"slack": -0.1616, "text": "a" * 10000}}
    )
    first = json.loads(app.observation(state))
    assert first["new_evidence"][0]["preview_truncated"]
    assert "-0.1616" in first["new_evidence"][0]["preview"]
    assert len(first["new_evidence"][0]["preview"]) <= 1800
    assert state.evidence[0].content == {"slack": -0.1616, "text": "a" * 10000}
    delta = json.loads(app.observation(state, after_evidence=1, after_operation=1))
    assert delta["new_evidence"] == [] and delta["new_operations"] == []
    assert "Runtime skills:" not in app.observation(state)


def test_host_lease_counts_whole_wall_time_and_rejects_concurrent_start(
    tmp_path: Path,
) -> None:
    app, _ = service(tmp_path)
    state = app.create("why?", ["s"])
    app.begin_host_session(state)
    with pytest.raises(InvestigationPolicyError, match="still active"):
        app.begin_host_session(app.store.load(state.investigation_id))
    finished = app.finish_host_session(
        state.investigation_id, initial_active_seconds=0, wall_seconds=180, failed=True
    )
    assert finished.active_seconds == 180 and finished.external_deadline is None
    assert finished.status == InvestigationStatus.STOPPED
    with pytest.raises(InvestigationPolicyError, match="terminal"):
        app.begin_host_session(finished)


def test_expired_host_cannot_reset_unrecorded_wall_time(tmp_path: Path) -> None:
    app, _ = service(tmp_path)
    state = app.create("why?", ["s"])
    state.external_deadline = datetime(2000, 1, 1, tzinfo=UTC)
    app.store.save(state, state.revision)
    with pytest.raises(InvestigationBudgetExceeded, match="persisted deadline"):
        app.begin_host_session(state)
    restored = app.store.load(state.investigation_id)
    assert restored.active_seconds == restored.budget.max_seconds
    assert restored.status == InvestigationStatus.STOPPED


def test_evidence_cli_dispatch_and_paging_are_same_checkpoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from query_agent.interfaces.cli import main

    root = tmp_path / "qa"
    app, _ = service(root / "investigations")
    state = app.create("why?", ["s"])
    app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="retrieve STA",
            reads=[
                ReadOperation(path="/snapshots/s/timing-paths", purpose="worst path")
            ],
        ),
    )
    assert (
        main(
            [
                "evidence",
                state.investigation_id,
                "--state-root",
                str(root),
                "--evidence-id",
                "ev-page",
                "--max-characters",
                "50",
            ]
        )
        == 0
    )
    page = json.loads(capsys.readouterr().out)
    assert page["text"] == state.evidence[0].model_dump_json()[:50]
    assert page["next_offset"] == 50
    assert len(page["sha256"]) == 64
    updated = app.store.load(state.investigation_id)
    assert updated.tool_calls_used == state.tool_calls_used + 1
    assert updated.read_bytes_used > state.read_bytes_used
    assert updated.operations[-1].kind == "evidence_page"


def test_bounded_context_can_expand_exact_saved_evidence(tmp_path: Path) -> None:
    app, _ = service(tmp_path)
    state = app.create("investigate", ["s"])
    state = app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="obtain evidence",
            reads=[ReadOperation(path="/snapshots/s/timing-paths", purpose="read")],
        ),
    )
    original = state.evidence[0].model_copy(
        update={"content": {"slack": -0.1616, "source_text": "tail" * 20000}}
    )
    state.evidence[0] = original
    context = json.loads(app.context(state).split("Investigation state:\n")[1])
    assert context["evidence"][0]["preview_truncated"]
    assert len(app.context(state)) < 20000
    state = app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="expand saved response",
            reads=[ReadOperation(path="/evidence/ev-page/page", purpose="expand")],
        ),
    )
    page = state.evidence[-1]
    assert isinstance(page.content, dict)
    assert (
        page.content["text"] == json.dumps(original.content, ensure_ascii=False)[:6000]
    )
    assert page.content["next_offset"] == 6000
    assert page.status == EvidenceStatus.PARTIAL
    assert state.evidence[0] == original
    state = app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="check access restriction",
            reads=[ReadOperation(path="/evidence/unknown/page", purpose="scope check")],
        ),
    )
    assert state.operations[-1].status == "failed"
    assert "belong" in (state.operations[-1].error or "")


def test_execution_reader_checks_parent_before_excerpt(
    tmp_path: Path,
) -> None:
    from unittest.mock import MagicMock

    execution = MagicMock()
    execution.run.return_value = {
        "design_id": "gcd",
        "labels": {"parent_snapshot_id": "s"},
        "status": "failed",
        "run_id": "native-failure",
    }
    execution.logs.return_value = {"text": "actual library load error"}
    execution.base_url = "http://ef"
    reads = ScopedDataReads(EdaAiClient("http://df"), tmp_path, execution)
    evidence = reads.read(
        ReadOperation(
            path="/executions/native-failure/logs", purpose="inspect the real failure"
        ),
        [scope()],
    )
    assert evidence.source_kind == EvidenceSourceKind.EXECUTION_RUN
    assert evidence.scope.snapshot_id == "s"
    execution.run.return_value = {
        "design_id": "gcd",
        "labels": {
            "parent_snapshot_id": "another",
            "analysis_of_run_id": scope().run_id,
        },
    }
    execution.logs.reset_mock()
    with pytest.raises(ValueError, match="fixed investigation scope"):
        reads.read(
            ReadOperation(
                path="/executions/native-failure/logs", purpose="wrong parent"
            ),
            [scope()],
        )
    execution.logs.assert_not_called()


def test_source_point_preview_preserves_deep_numeric_observations() -> None:
    from query_agent.application.investigation_context import compact

    point: dict[str, JsonValue] = {
        "pin": "u/A[0]",
        "arrival": 4.316e-10,
        "cell": "BUF_X1",
    }
    response: JsonValue = {
        "data": {"fragments": [{"original": {"check": {"source_path": [point]}}}]}
    }
    view = compact(response)
    text = json.dumps(view)
    assert "u/A[0]" in text and "4.316e-10" in text and "BUF_X1" in text
    many = compact(list(range(20)))
    assert isinstance(many, dict)
    assert many["preview_only"] is True and many["original_item_count"] == 20
    assert "complete" not in many  # A preview limit must not change data coverage.


def test_saved_projection_preserves_all_selected_points_without_retruncation(
    tmp_path: Path,
) -> None:
    from query_agent.application.investigation_context import evidence_view

    app, _ = service(tmp_path)
    state = app.create("investigate", ["s"])
    state = app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="read original source",
            reads=[ReadOperation(path="/snapshots/s/timing-paths", purpose="read")],
        ),
    )
    points: list[JsonValue] = [{"pin": f"u/{i}", "arrival": i} for i in range(30)]
    state.evidence[0] = state.evidence[0].model_copy(
        update={"content": {"data": {"raw/points": points}, "metadata": "x" * 20000}}
    )
    operation = ReadOperation(
        path="/evidence/ev-page/page",
        purpose="retrieve all points without repeated metadata",
        arguments=[OperationArgument(name="pointer", value="/data/raw~1points")],
    )
    state = app.apply(
        state,
        InvestigationDecision(
            action="read", reasoning_summary="expand selected points", reads=[operation]
        ),
    )
    page = state.evidence[-1]
    assert isinstance(page.content, dict)
    assert json.loads(str(page.content["text"])) == points
    assert page.content["complete"] is True
    assert page.scope == state.evidence[0].scope
    view = evidence_view(page, 100)
    assert view["preview_truncated"] is False
    assert view["content"] == page.content
    assert state.evidence[0].content != page.content
    for pointer in ("data", "/missing", "/data/raw~1points/01"):
        state = app.apply(
            state,
            InvestigationDecision(
                action="read",
                reasoning_summary="check invalid selection",
                reads=[
                    operation.model_copy(
                        update={
                            "arguments": [
                                OperationArgument(name="pointer", value=pointer)
                            ]
                        }
                    )
                ],
            ),
        )
        assert state.operations[-1].status == "failed"


def test_reverse_investigation_comparison_rejected_before_data_access(
    tmp_path: Path,
) -> None:
    from unittest.mock import MagicMock

    client = MagicMock(spec=EdaAiClient)
    reader = ScopedDataReads(client, tmp_path / "evidence")
    baseline = FixedScope(
        snapshot_id="b",
        design_id="chip",
        revision_id="before",
        run_id="run-b",
        stage="finish",
        role="baseline",
    )
    candidate = baseline.model_copy(
        update={
            "snapshot_id": "c",
            "revision_id": "after",
            "run_id": "run-c",
            "role": "candidate",
        }
    )
    with pytest.raises(ValueError, match="candidate minus baseline"):
        reader.read(
            ReadOperation(path="/snapshots/c/compare/b/inventory", purpose="compare"),
            [baseline, candidate],
        )
    client.read_query.assert_not_called()


def test_partial_delivery_review_preserves_budget_and_allows_honest_stop(
    tmp_path: Path,
) -> None:
    app, analysis = service(tmp_path)
    state = app.create("investigate the missing measurements", ["s"])
    decision = InvestigationDecision(
        action="answer",
        reasoning_summary="deliver a partial result",
        answer=InvestigationAnswer(
            summary="The required fixed input is absent; a conclusion is unavailable.",
            outcome="partial",
            missing_evidence=["original SDC is absent"],
        ),
    )
    original_budget = state.budget
    with pytest.raises(InvestigationPolicyError, match="pre-delivery review"):
        app.apply(state, decision)
    restored = app.store.load(state.investigation_id)
    assert restored.status == InvestigationStatus.ACTIVE
    assert restored.answer is None and restored.draft_answer == decision.answer
    assert restored.completion_review_done and restored.budget == original_budget
    assert not analysis.requests
    # The review is advice to continue where possible, never a fabricated pass.
    restored = app.apply(restored, decision)
    assert restored.status == InvestigationStatus.ANSWERED
    assert restored.answer and restored.answer.outcome == "partial"


def test_source_catalog_deduplication_does_not_claim_missing_facts(
    tmp_path: Path,
) -> None:
    from query_agent.application.investigation_context import evidence_view

    app, _ = service(tmp_path)
    state = app.create("investigate", ["s"])
    state = app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="read source",
            reads=[ReadOperation(path="/snapshots/s/timing-paths", purpose="read")],
        ),
    )
    item = state.evidence[0].model_copy(
        update={
            "content": {
                "artifact_id": "source",
                "sha256": "a" * 64,
                "text": "actual slack -0.2 ns",
            }
        }
    )
    view = evidence_view(item, 6000)
    assert view["preview_truncated"] is False
    assert isinstance(view["content"], dict)
    assert view["content"]["text"] == "actual slack -0.2 ns"


def test_scope_request_keeps_ambiguity_before_investigation_effects(
    tmp_path: Path,
) -> None:
    from unittest.mock import MagicMock

    from query_agent.adapters.investigation.scope import resolve_requests

    client = MagicMock()
    client.read_query.return_value = {
        "status": "partial",
        "data": {"candidates": [{"snapshot_id": "s"}, {"snapshot_id": "other"}]},
    }
    result = resolve_requests(
        client, [{"revision_id": "candidate"}], question="why worse?", output=tmp_path
    )
    assert result["status"] == "needs_scope" and result["snapshot_ids"] == []
    assert len(list(tmp_path.glob("scope-*.json"))) == 1


@pytest.mark.parametrize("key", ["to", "timing", "physical"])
def test_unbound_fact_argument_never_leaves_agent(
    reader: ScopedDataReads, key: str
) -> None:
    read = ReadOperation(
        path="/snapshots/s/facts",
        purpose="scope",
        arguments=[
            OperationArgument(name="task", value="summary"),
            OperationArgument(name=key, value="unbound"),
        ],
    )
    with pytest.raises(ValueError, match="fixed"):
        reader.read(read, [scope()])
    assert not Wire.calls


def test_reverse_fact_delta_never_leaves_agent(reader: ScopedDataReads) -> None:
    read = ReadOperation(
        path="/snapshots/b/facts",
        purpose="delta",
        arguments=[
            OperationArgument(name="task", value="changes"),
            OperationArgument(name="to", value="s"),
        ],
    )
    with pytest.raises(ValueError, match="baseline"):
        reader.read(
            read,
            [
                scope().model_copy(update={"role": "baseline"}),
                scope("b").model_copy(update={"role": "candidate"}),
            ],
        )
    assert not Wire.calls


class Facts(Data):
    def resolve_scope(self, snapshot_id: str, role: str) -> FixedScope:
        return (
            super()
            .resolve_scope(snapshot_id, role)
            .model_copy(update={"fact_domains": ("metrics",)})
        )

    def read(self, operation: ReadOperation, scopes: list[FixedScope]) -> Evidence:
        original = super().read(operation, scopes)
        if not operation.path.endswith("/facts"):
            return original
        return original.model_copy(
            update={
                "status": EvidenceStatus.SUFFICIENT,
                "content": {
                    "tool": "engineering_facts",
                    "data": {
                        "selectors": {"task": "metrics"},
                        "proof": {"large": "source-details" * 4000},
                        "answer": {"WS": {"value": 0.25, "unit": "ns"}},
                        "receipt": "a" * 64,
                        "missing_fields": [],
                    },
                },
            }
        )


def test_only_durable_checkpoint_carries_full_proof(tmp_path: Path) -> None:
    app, _ = service(tmp_path)
    app.data = Facts()
    state = app.create("What is the signed WS?", ["s"])
    assert state.fact_mode and not state.skills
    assert len(app.context(state)) < 4500 and "task=metrics" in app.context(state)
    app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="WS",
            reads=[ReadOperation(path="/snapshots/s/facts", purpose="signed slack")],
        ),
    )
    observation = app.observation(state)
    assert "source-details" not in observation and "source-details" not in app.context(
        state
    )
    assert "source-details" in app.store.load(state.investigation_id).model_dump_json()
    view = json.loads(observation)["new_evidence"][0]
    assert not view["preview_truncated"]
    assert json.loads(view["preview"])["answer"]["WS"]["value"] == 0.25
    app.apply(
        state,
        InvestigationDecision(
            action="read",
            reasoning_summary="more evidence",
            reads=[ReadOperation(path="/snapshots/s/summary", purpose="expand")],
        ),
    )
    assert not state.fact_mode and len(state.skills) == 4
    assert not app.create("Why did timing fail?", ["s"]).fact_mode


def test_reuse_requires_same_import_and_never_overrides_fresh(tmp_path: Path) -> None:
    app, analysis = service(tmp_path)
    app.data = Facts()
    state = app.create("rerun timing", ["s"])
    original = AnalysisRequest(
        snapshot_id="s", question_to_verify="verify A", to_pin="a/D"
    )
    child = scope("child").model_copy(
        update={
            "role": "supplement",
            "parent_snapshot_id": "s",
            "fact_domains": ("timing",),
        }
    )
    state.scopes.append(child)
    state.pending_analyses.append(
        AnalysisTicket(
            run_id="prior",
            snapshot_id="child",
            parent_snapshot_id="s",
            request=original,
            status="imported",
        )
    )
    request = original.model_copy(update={"reuse_imported": True})
    decision = InvestigationDecision(
        action="analyze", analysis=request, reasoning_summary="verify A"
    )
    assert app.plan_analysis(state, decision).reads[0].path == "/snapshots/child/facts"
    for changes in (
        {"to_pin": "b/D"},
        {"reuse_imported": False},
        {"path_count": 4},
        {"check": "hold"},
    ):
        changed = decision.model_copy(
            update={"analysis": request.model_copy(update=changes)}
        )
        assert app.plan_analysis(state, changed).action == "analyze"
    app.apply(state, decision)
    assert (
        not analysis.requests
        and state.analyses_used == 0
        and state.tool_calls_used == 1
    )
    assert (
        state.operations[-1].kind == "read"
        and state.operations[-1].status == "succeeded"
    )


@pytest.mark.parametrize(
    "question",
    [
        "查下WNS",
        "WNS是多少?",
        "宏块数量是多少?",
        "How many macros are there?",
        "查HOLD_WS",
    ],
)
def test_bilingual_fact_route(tmp_path: Path, question: str) -> None:
    app, _ = service(tmp_path)
    app.data = Facts()
    assert app.create(question, ["s"]).fact_mode


@pytest.mark.parametrize(
    "question",
    [
        "news",
        "internet",
        "ghost_setup_error",
        "为何WNS变差",
        "重跑hold",
        "fresh native setup",
        "路径约束",
    ],
)
def test_complex_or_unrelated_keeps_catalog(tmp_path: Path, question: str) -> None:
    app, _ = service(tmp_path)
    app.data = Facts()
    assert not app.create(question, ["s"]).fact_mode


def test_verified_question_precedes_model_and_keeps_checkpoint(tmp_path: Path) -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    app, _ = service(tmp_path)
    app.planner = StoredQuestions()
    app.data = Facts()
    state = app.create("查下WS", ["s"])
    assert state.status == InvestigationStatus.ANSWERED and state.answer
    assert state.answer.summary == "WS=0.25 ns"
    view = investigation_cli.answer_view(state)
    assert view["answer"]["WS"]["value"] == 0.25 and view["receipt"] == "a" * 64
    assert (
        len(json.dumps(view)) < 500
        and view["evidence_id"] == state.evidence[0].evidence_id
    )
    assert state.answer.claims[0].evidence_ids == [state.evidence[0].evidence_id]
    assert state.steps_used == 2 and state.tool_calls_used == 1
    assert (
        not state.skills
        and "source-details" in app.store.load(state.investigation_id).model_dump_json()
    )
    assert not app.create("为什么WS变差", ["s"]).operations
    assert not app.create("WS", ["s", "b"]).operations
    assert not app.create(
        "WS", ["s"], budget=InvestigationBudget(max_steps=1)
    ).operations
    limited = app.create("WS", ["s"], budget=InvestigationBudget(max_read_bytes=1024))
    assert limited.status == InvestigationStatus.STOPPED and not limited.answer


def test_automatic_incomplete_read_returns_to_investigation(tmp_path: Path) -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    class Partial(Facts):
        def read(self, operation: ReadOperation, scopes: list[FixedScope]) -> Evidence:
            return (
                super()
                .read(operation, scopes)
                .model_copy(update={"status": EvidenceStatus.PARTIAL})
            )

    app, _ = service(tmp_path)
    app.planner = StoredQuestions()
    app.data = Partial()
    state = app.create("WS", ["s"])
    assert not state.answer and not state.fact_mode and state.skills and state.evidence
    assert investigation_cli.answer_view(state)["answer"] is None


def test_planner_declines_ambiguous_and_extra_runs() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    planner = StoredQuestions()
    a = scope().model_copy(update={"fact_domains": ("metrics",), "role": "baseline"})
    b = scope("b").model_copy(
        update={"fact_domains": ("metrics",), "role": "candidate"}
    )
    read = planner.plan("compare WS", [a, b])
    assert read and read.path == "/snapshots/s/facts"
    assert {v.name: v.value for v in read.arguments}["to"] == "b"
    assert not planner.plan("compare WS", [a, b, b])
    assert not planner.plan(
        "compare WS",
        [a, b, b.model_copy(update={"run_id": "another", "fact_domains": ("timing",)})],
    )


def test_initial_evidence_never_answers_a_larger_question(tmp_path: Path) -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    class Physical(Facts):
        def resolve_scope(self, snapshot_id: str, role: str) -> FixedScope:
            return (
                super()
                .resolve_scope(snapshot_id, role)
                .model_copy(update={"fact_domains": ("physical",)})
            )

    app, _ = service(tmp_path)
    app.planner = StoredQuestions()
    app.data = Physical()
    question = "For instance U7 at finish, report bbox and analyze placement."
    assert not app.create(question, ["s"]).operations
    state = app.create(question, ["s"], prepare_evidence=True)
    assert len(state.evidence) == 1 and state.status == InvestigationStatus.ACTIVE
    assert not state.answer and state.tool_calls_used == 1 and state.steps_used == 1
    assert not app.create(
        question.replace("finish", "global_route"), ["s"], prepare_evidence=True
    ).operations
    assert not app.create(
        question,
        ["s"],
        prepare_evidence=True,
        budget=InvestigationBudget(max_tool_calls=1),
    ).operations


def test_preparation_checks_stage_of_target_scope_only() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    planner = StoredQuestions()
    physical = scope().model_copy(update={"fact_domains": ("physical",)})
    timing = physical.model_copy(
        update={"stage": "timing", "snapshot_id": "t", "fact_domains": ("timing",)}
    )
    question = "For net _000_ at finish, report fanout and explain its impact."
    op = planner.prepare(question, [physical, timing])
    assert op and op.path == "/snapshots/s/facts"
    assert (
        planner.prepare(question.replace("finish", "timing"), [physical, timing])
        is None
    )


def test_stage_questions_keep_order_and_decline_extra_scope() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    planner = StoredQuestions()
    place = scope("p").model_copy(
        update={"stage": "place", "fact_domains": ("physical",)}
    )
    finish = place.model_copy(update={"stage": "finish", "snapshot_id": "f"})
    text = "place→finish 位移 Core/R[3]"
    op = planner.plan(text, [finish, place])
    assert op and op.path == "/snapshots/p/facts"
    assert {a.name: a.value for a in op.arguments} == {
        "task": "movement",
        "name": "Core/R[3]",
        "to": "f",
    }
    assert planner.plan("finish top 3 fanout", [finish, place])
    assert not planner.plan(text, [finish, finish, place])
    assert not planner.plan(
        text, [finish.model_copy(update={"run_id": "other"}), place]
    )
    assert not planner.plan("finish worst hold to R/D", [finish, place])
    assert not planner.plan("finish worst hold endpoints", [finish, place])
    assert not planner.plan("finish top 3 fanout and explain impact", [finish, place])


def test_stage_path_history_checks_each_timing_binding() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    planner = StoredQuestions()
    scopes = [
        scope().model_copy(
            update={
                "stage": name,
                "snapshot_id": "snap-" + name,
                "fact_domains": ("timing",),
            }
        )
        for name in ("input", "place", "finish")
    ]
    question = "input→place→finish setup 路径变化 A/Q → B/D"
    op = planner.plan(question, scopes[::-1])
    assert op and op.path == "/snapshots/snap-input/facts"
    assert {a.name: a.value for a in op.arguments}["via"] == "snap-place"
    scopes[1] = scopes[1].model_copy(update={"fact_domains": ("physical",)})
    assert not planner.plan(question, scopes)


def test_stage_review_requires_physical_stages_and_destination_timing() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    plan = StoredQuestions().plan
    left = scope("a").model_copy(
        update={"stage": "place", "fact_domains": ("physical",)}
    )
    right = left.model_copy(
        update={
            "snapshot_id": "b",
            "stage": "global_route",
            "fact_domains": ("physical", "timing"),
        }
    )
    text = "从布局到全局布线 阶段体检"
    action = plan(text, [right, left])
    assert action and action.path == "/snapshots/a/facts"
    assert {x.name: x.value for x in action.arguments} == {
        "task": "stage_review",
        "to": "b",
    }
    physical = right.model_copy(update={"fact_domains": ("physical",)})
    assert not plan(text, [left, physical])
    assert not plan("全局布线 复核最差建立路径", [physical])
    assert plan("全局布线 复核最差建立路径", [right])
    assert plan("全局布线 区域统计 [1,0,2,4] 微米", [physical])
    assert not plan(text, [left, right.model_copy(update={"run_id": "other"})])


def test_numeric_questions_only_bind_the_requested_domains() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    planner = StoredQuestions()
    timing = scope().model_copy(
        update={"stage": "global_route", "fact_domains": ("timing",)}
    )
    physical = timing.model_copy(update={"fact_domains": ("physical",)})
    assert planner.plan("global_route hold slack < 0 ns", [timing])
    assert not planner.plan("global_route hold slack < 0 ns", [physical])
    assert planner.plan("global_route net count > 5", [physical])
    assert not planner.plan("global_route net count > 5", [timing])
    assert not planner.plan("net count > 5", [physical])
    left = physical.model_copy(
        update={"role": "baseline", "snapshot_id": "p", "stage": "place"}
    )
    right = physical.model_copy(
        update={"role": "candidate", "fact_domains": ("physical", "timing")}
    )
    query = "added instances > 3 and setup slack < 0 ns"
    op = planner.plan(query, [right, left])
    assert op and op.path == "/snapshots/p/facts"
    assert {a.name: a.value for a in op.arguments} == {
        "task": "measure",
        "measures": "added_count>3,setup_slack_ns<0",
        "to": "s",
    }
    assert not planner.plan(query, [left, right.model_copy(update={"run_id": "other"})])
    assert not planner.plan(
        query, [left, right.model_copy(update={"fact_domains": ("physical",)})]
    )
    assert not planner.plan(
        query, [left.model_copy(update={"fact_domains": ("timing",)}), right]
    )
    assert not planner.plan("place net count > 5", [left, right])


def test_numeric_suggestions_keep_the_question_open() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    planner = StoredQuestions()
    left = scope().model_copy(
        update={"stage": "place", "role": "baseline", "fact_domains": ("physical",)}
    )
    right = left.model_copy(
        update={
            "stage": "global_route",
            "snapshot_id": "g",
            "role": "candidate",
            "fact_domains": ("physical", "timing"),
        }
    )
    question = "比较新增实例数和最差 hold 裕量, 说明可能的根因"
    assert planner.plan(question, [left, right]) is None
    op = planner.prepare(question, [right, left])
    assert op and op.path == "/snapshots/s/facts"
    assert {a.name: a.value for a in op.arguments} == {
        "task": "measure",
        "to": "g",
        "measures": "added_count,hold_slack_ns,instance_count",
    }
    assert not planner.prepare(
        question, [left, right.model_copy(update={"fact_domains": ("physical",)})]
    )
    assert not planner.prepare(
        question, [left, right.model_copy(update={"run_id": "other"})]
    )
    assert not planner.prepare("重跑后" + question, [left, right])


def test_unresolved_measurements_show_observations_without_an_answer(
    tmp_path: Path,
) -> None:
    app, _ = service(tmp_path)
    state = app.create("Investigate the discrepancy", ["s"])
    item = Facts().read(
        ReadOperation(path="/snapshots/s/facts", purpose="collect observations"),
        state.scopes,
    )
    assert isinstance(item.content, dict)
    data = item.content["data"]
    assert isinstance(data, dict)
    data["selectors"] = {"task": "measure"}
    data["answer"] = {"stage": "finish", "values": {"instance_count": 7}}
    state.evidence.append(item)
    view = investigation_cli.answer_view(state)
    assert view["answer"] is None and view["status"] == "active"
    assert view["evidence_only"]["observations"] == data["answer"]
    assert "source-details" not in json.dumps(view)
    data["missing_fields"] = ["inventory"]
    assert "evidence_only" not in investigation_cli.answer_view(state)


def test_trace_requires_timing_and_physical_for_every_stage() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    stages = [
        scope().model_copy(
            update={
                "stage": name,
                "snapshot_id": "snap-" + name,
                "fact_domains": ("timing", "physical"),
            }
        )
        for name in ("place", "global_route")
    ]
    planner = StoredQuestions()
    text = "从布局到全局布线 追踪建立路径 src/Q 到 dst/D"
    op = planner.plan(text, stages[::-1])
    assert op and op.path == "/snapshots/snap-place/facts"
    args = {a.name: a.value for a in op.arguments}
    assert args["task"] == "path_trace" and args["to"] == "snap-global_route"
    for domains in (("timing",), ("physical",)):
        incomplete = stages[1].model_copy(update={"fact_domains": domains})
        assert planner.plan(text, [stages[0], incomplete]) is None
    assert planner.plan(text + " 并重新运行", stages) is None


def test_connection_reads_require_physical_evidence_including_middle_stage() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    stages = [
        scope().model_copy(
            update={
                "stage": name,
                "snapshot_id": "snap-" + name,
                "fact_domains": ("physical",),
            }
        )
        for name in ("place", "cts", "global_route")
    ]
    planner = StoredQuestions()
    text = 'place -> cts -> global_route shared links "top/A[1]" and "top/B"'
    op = planner.plan(text, stages[::-1])
    assert op and op.path == "/snapshots/snap-place/facts"
    args = {a.name: a.value for a in op.arguments}
    assert args["task"] == "shared_links" and args["to"] == "snap-global_route"
    assert args["via"] == "snap-cts" and args["name"] == "top/A[1]"
    for i in range(3):
        wrong = stages.copy()
        wrong[i] = stages[i].model_copy(update={"fact_domains": ("timing",)})
        assert planner.plan(text, wrong) is None
    for tail in (" and explain why", " 并重新运行", " excluding clock buffers"):
        assert planner.plan(text + tail, stages) is None


def test_reporting_checks_each_bound_domain() -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    def fixed(stage: str, *domains: str) -> FixedScope:
        return scope().model_copy(
            update=dict(stage=stage, snapshot_id="s-" + stage, fact_domains=domains)
        )

    planner = StoredQuestions()
    timing = fixed("place", "timing")
    physical = fixed("place", "physical")
    both = fixed("place", "physical", "timing")
    for text, good, bad in [
        ("place 时钟表", timing, physical),
        ("place worst max path", timing, physical),
        ("place core geometry", physical, timing),
        ("place 设计规模", physical, timing),
        ("place 区域统计和宏名单 [0,0,1,1] um", physical, timing),
    ]:
        assert planner.plan(text, [good])
        assert not planner.plan(text, [bad])
    for stage in (timing, physical):
        assert not planner.plan("place stage brief", [stage])
    assert planner.plan("place stage brief", [both])
    assert not planner.plan("place stage brief and explain why", [both])
    text = "Is cts worst max slack no worse than at place?"
    destination = fixed("cts", "timing")
    assert planner.plan(text, [destination, timing])
    assert not planner.plan(text, [destination, physical])
    assert not planner.plan(text, [fixed("cts", "physical"), timing])
    assert not planner.plan(
        text, [destination.model_copy(update={"run_id": "other"}), timing]
    )


def test_run_scope_is_unambiguous_and_missing_stage_never_reads() -> None:
    client = Mock(spec=EdaAiClient)
    for question, current, baseline in [
        ("Why has timing changed?", None, None),
        ("stage brief", None, None),
        ("finish clocks", "place", None),
        ("place clocks", None, "place"),
        ("place clocks", "place", "place"),
        ("place clocks and rerun STA", None, None),
    ]:
        with pytest.raises(ValueError):
            bind_run(client, "run-s", question, current=current, baseline=baseline)
    client.resolve_scope.assert_not_called()
    row = scope().model_dump(exclude={"role", "parent_snapshot_id", "fact_domains"})
    candidates = [row]
    client.resolve_scope.return_value = {
        "tool": "resolve_scope",
        "contract_version": "0.2",
        "scope": row,
        "missing": [],
        "status": "available",
        "data": {"snapshot": row, "candidates": candidates},
    }
    assert bind_run(client, "run-s", "finish clocks", current=None, baseline=None) == [
        scope()
    ]
    client.resolve_scope.assert_called_once_with(
        run_id="run-s", stage="finish", origin="flow"
    )
    candidates.append(row)
    with pytest.raises(EdaAiError):
        bind_run(client, "run-s", "clocks", current="finish", baseline=None)


@pytest.mark.parametrize(
    "key", ["stage", "run_id", "snapshot_id", "revision_id", "design_id"]
)
def test_pinned_run_scope_is_checked_before_any_effect(
    tmp_path: Path, key: str
) -> None:
    app, analysis = service(tmp_path)
    with pytest.raises(InvestigationPolicyError, match="pinned scope"):
        app.create(
            "finish clocks",
            ["s"],
            run_binding=[scope().model_copy(update={key: "other"})],
        )
    assert not list(tmp_path.rglob("state.json"))
    assert not analysis.requests
    state = app.create("finish clocks", ["s"], run_binding=[scope()])
    assert state.scopes == [scope()]


def test_unresolved_run_requests_do_not_start_investigations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                "investigate",
                "why did timing change?",
                "--run",
                "run-s",
                "--state-root",
                str(tmp_path),
                "--output",
                "answer",
            ]
        )
        == 2
    )
    assert json.loads(capsys.readouterr().out)["status"] == "needs_scope"
    assert not list(tmp_path.rglob("state.json"))


def background() -> InvestigationBackground:
    return InvestigationBackground.model_validate(
        {
            "text": "Scope-bound objective and specialist capabilities.",
            "design_id": "gcd",
            "snapshots": [{"snapshot_id": "s", "run_id": "run-s"}],
        }
    )


def test_background_cannot_change_scope_or_be_lost_on_resume(tmp_path: Path) -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    app, analysis = service(tmp_path)
    app.data = Facts()
    app.planner = StoredQuestions()
    info = background()
    for wrong in (
        info.model_copy(update={"design_id": "other"}),
        info.model_copy(
            update={
                "snapshots": (info.snapshots[0].model_copy(update={"run_id": "other"}),)
            }
        ),
        info.model_copy(
            update={
                "snapshots": (
                    info.snapshots[0].model_copy(update={"snapshot_id": "other"}),
                )
            }
        ),
    ):
        with pytest.raises(InvestigationPolicyError, match="background"):
            app.create("WS", ["s"], background=wrong)
    assert not list(tmp_path.rglob("state.json"))
    assert not analysis.requests
    question = "WS\nExplain the cause and rerun."
    state = app.create(question, ["s"], background=info)
    assert not state.answer and not state.evidence
    saved = app.store.load(state.investigation_id)
    assert saved.question == question
    assert saved.background == info
    assert info.text in app.context(saved) and len(saved.skills) == 4
    saved.background = None
    with pytest.raises(ValueError, match="background"):
        app.store.save(saved, saved.revision)


def test_investigate_delivery_never_launches_model_for_complete_fact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    class ExportableFacts(Facts):
        def read(self, operation: ReadOperation, scopes: list[FixedScope]) -> Evidence:
            if operation.path.endswith("/summary"):
                return Inputs().read(operation, scopes)
            return super().read(operation, scopes)

    app, analysis = service(tmp_path)
    app.data = ExportableFacts()
    app.planner = StoredQuestions()
    monkeypatch.setattr(investigation_cli, "service", Mock(return_value=app))
    model = Mock(side_effect=AssertionError("unexpected model call"))
    monkeypatch.setattr(investigation_cli, "run_model", model)
    bg = tmp_path / "background.json"
    bg.write_text(background().model_dump_json())
    path = tmp_path / "delivery.json"
    assert (
        main(
            [
                "investigate",
                "WS",
                "--snapshot",
                "s",
                "--background",
                str(bg),
                "--output",
                "delivery",
                "--context-snapshot",
                "s",
                "--objective",
                "export",
                "--state-root",
                str(tmp_path),
                "--model",
                "codex",
                "--package-output",
                str(path),
            ]
        )
        == 0
    )
    model.assert_not_called()
    data = json.loads(capsys.readouterr().out)
    assert data["answer"] == {"WS": {"value": 0.25, "unit": "ns"}}
    assert data["receipt"] == data["fact_packet"]["data"]["receipt"] == "a" * 64
    assert data["evidence"] == [data["evidence_id"]]
    state = app.store.load(data["investigation_id"])
    assert state.question == "WS" and state.background == background()
    assert state.tool_calls_used == 2 and not state.skills
    assert not analysis.requests
    ctx = ProfessionalContext.model_validate_json(path.read_bytes())
    assert ctx.investigation_id == state.investigation_id
    assert [e.evidence_id for e in ctx.evidence] == data["evidence"]


class ReviewData(Data):
    def resolve_scope(self, snapshot_id: str, role: str) -> FixedScope:
        return (
            super()
            .resolve_scope(snapshot_id, role)
            .model_copy(update={"fact_domains": ("physical", "metrics", "timing")})
        )

    def read(self, operation: ReadOperation, scopes: list[FixedScope]) -> Evidence:
        import hashlib

        source = super().read(operation, scopes)
        options = {o.name: o.value for o in operation.arguments}
        rows = {"WS": {"value": 0.125, "unit": "ns", "corner": "tt"}}
        if options["task"] == "review":
            rows = {
                "baseline": rows,
                "candidate": {"WS": {"value": 0.25, "unit": "ns", "corner": "tt"}},
                "candidate_minus_baseline": {"WS": 0.125},
            }
        body = {
            "tool": "engineering_facts",
            "data": {
                "selectors": options,
                "receipt": "b" * 64,
                "missing_fields": list[str](),
                "snapshot_id": scopes[0].snapshot_id,
                "answer": {"metrics": rows},
                "proof": {
                    "archive": "all stored observations" * 40,
                    **{
                        (scope.role + "." if len(scopes) > 1 else "") + "WS": {
                            "snapshot": scope.model_dump(
                                exclude={"role", "parent_snapshot_id", "fact_domains"}
                            )
                        }
                        for scope in scopes
                    },
                },
            },
        }
        digest = hashlib.sha256(
            json.dumps(body, ensure_ascii=False, indent=2).encode()
        ).hexdigest()
        return source.model_copy(
            update={
                "status": EvidenceStatus.SUFFICIENT,
                "content": body,
                "provenance": source.provenance.model_copy(
                    update={"provider": "data-interface", "source_hash": digest}
                ),
            }
        )


@pytest.mark.parametrize("pair", [False, True])
def test_open_review_preserves_question_and_has_one_checked_observation(
    tmp_path: Path, pair: bool
) -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    app, analysis = service(tmp_path)
    app.data = ReviewData()
    app.planner = StoredQuestions()
    ids = ["s", "other"] if pair else ["s"]
    info = InvestigationBackground.model_validate(
        dict(
            design_id="gcd",
            text="Frozen caller conditions.",
            snapshots=[dict(snapshot_id=s, run_id="run-" + s) for s in ids],
        )
    )
    question = "Check measured figures. Explain uncertainty before proposing a change."
    state = app.create(question, ids, prepare_review=True, background=info)
    saved = app.store.load(state.investigation_id)
    assert saved.status == InvestigationStatus.ACTIVE and saved.answer is None
    assert (
        saved.question == question
        and saved.background == info
        and len(saved.skills) == 4
    )
    assert saved.steps_used == saved.tool_calls_used == len(saved.evidence) == 1
    assert saved.analyses_used == 0 and not analysis.requests
    view = investigation_cli.answer_view(saved)
    assert view["answer"] is None and "receipt" not in view
    assert view["evidence_only"]["measurements_from"] == "ev-page"
    ctx = app.context(saved, opening=True)
    assert info.text in ctx and question in ctx and "measurements_from" in ctx
    assert all(s.content in ctx for s in saved.skills)
    assert "Read paths:" not in ctx and "Read paths:" in app.context(saved)
    assert "all stored observations" not in ctx
    decision = InvestigationDecision(
        action="answer",
        reasoning_summary="Only readings.",
        measurements_from="ev-page",
        answer=InvestigationAnswer(
            outcome="partial",
            summary="No independent mechanism evidence.",
            missing_evidence=["controlled experiment"],
        ),
    )
    with pytest.raises(InvestigationPolicyError, match="pre-delivery review"):
        app.apply(saved, decision)
    reviewed = app.store.load(state.investigation_id)
    assert reviewed.completion_review_done and reviewed.draft_answer
    saved = app.apply(
        reviewed,
        decision.model_copy(update={"answer": reviewed.draft_answer})
        if pair
        else decision,
    )
    assert saved.answer is not None and saved.answer.outcome == "partial"
    assert saved.answer.missing_evidence == ["controlled experiment"]
    (claim,) = saved.answer.claims
    assert view["evidence_only"]["measurements"] == claim.text
    assert claim.evidence_ids == ["ev-page"] and claim.certainty == "observed"
    assert claim.kind == ("comparison" if pair else "fact")
    assert "WS tt 0.125 ns" in view["evidence_only"]["readings"]
    assert "[s] WS=0.125 ns @tt" in claim.text
    if pair:
        assert "increased by 0.125 ns" in view["evidence_only"]["readings"]
        assert "[other] WS=0.25 ns @tt (Δ +0.125 ns)" in claim.text
    assert saved.tool_calls_used == 1 and saved.confirmed_facts == [claim]
    assert decision.answer and not decision.answer.claims


def test_review_is_optional_scoped_and_budgeted(tmp_path: Path) -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    app, _ = service(tmp_path)
    app.data = ReviewData()
    planner = StoredQuestions()
    app.planner = planner
    text = "Explain the cause."
    with pytest.raises(InvestigationPolicyError, match="background"):
        app.create(text, ["s"], prepare_review=True)
    assert not app.create(text, ["s"], background=background()).operations
    for b in [InvestigationBudget(max_steps=1), InvestigationBudget(max_tool_calls=1)]:
        state = app.create(
            text, ["s"], background=background(), budget=b, prepare_review=True
        )
        assert not state.operations
    state = app.create(
        text,
        ["s"],
        background=background(),
        prepare_review=True,
        budget=InvestigationBudget(max_read_bytes=1024),
    )
    assert state.status == InvestigationStatus.STOPPED and not state.evidence
    s = app.data.resolve_scope("s", "subject")
    assert not planner.review([s, s])
    for key, value in [
        ("role", "supplement"),
        ("parent_snapshot_id", "other"),
        ("fact_domains", ("timing",)),
    ]:
        assert not planner.review([s.model_copy(update={key: value})])


@pytest.mark.parametrize(
    "defect", ["unknown", "partial", "content", "scope", "untrusted", "causal"]
)
def test_measured_claim_must_be_a_valid_reference(tmp_path: Path, defect: str) -> None:
    from query_agent.adapters.investigation.questions import StoredQuestions

    app, _ = service(tmp_path)
    app.data = ReviewData()
    app.planner = StoredQuestions()
    state = app.create(
        "Check this run.", ["s"], background=background(), prepare_review=True
    )
    item = state.evidence[0]
    if defect == "partial":
        item = item.model_copy(update={"status": EvidenceStatus.PARTIAL})
    if defect == "content":
        assert isinstance(item.content, dict)
        item.content["status"] = "changed"
    if defect == "scope":
        item = item.model_copy(update={"scope": EvidenceScope(snapshot_id="another")})
    if defect == "untrusted":
        item = item.model_copy(
            update={"locator": EvidenceLocator(uri="http://df/summary")}
        )
    state.evidence[0] = item
    claims = (
        [
            AnswerClaim(
                text="Cause proven.",
                kind="causal",
                certainty="observed",
                evidence_ids=[item.evidence_id],
            )
        ]
        if defect == "causal"
        else []
    )
    with pytest.raises(InvestigationPolicyError):
        app.apply(
            state,
            InvestigationDecision(
                action="answer",
                reasoning_summary="Check evidence.",
                measurements_from="missing"
                if defect == "unknown"
                else item.evidence_id,
                answer=InvestigationAnswer(
                    outcome="answered", summary="Numbers", claims=claims
                ),
            ),
        )
    assert state.answer is None and state.steps_used == 1


@pytest.mark.parametrize("defect", ["corner", "unit", "delta", "proof", "binding"])
def test_reject_inconsistent_review_even_with_matching_hash(
    tmp_path: Path, defect: str
) -> None:
    import hashlib
    from typing import Any, cast

    from query_agent.adapters.investigation.questions import StoredQuestions
    from query_agent.application.review import measured_review
    from query_agent.domain.evidence import evidence_bytes

    app, _ = service(tmp_path)
    app.data = ReviewData()
    app.planner = StoredQuestions()
    state = app.create("candidate review", ["s", "other"])
    item = state.evidence[0]
    assert measured_review(item, state) is not None
    data = cast(dict[str, Any], item.content)["data"]
    metrics = data["answer"]["metrics"]
    if defect in ("corner", "unit"):
        metrics["candidate"]["WS"][defect] = "changed"
    if defect == "delta":
        metrics["candidate_minus_baseline"]["WS"] = -0.125
    if defect == "proof":
        data["proof"]["candidate.WS"]["snapshot"]["run_id"] = "another"
    if defect == "binding":
        data["selectors"]["to_timing"] = "s"
    altered = item.model_copy(
        update={
            "provenance": item.provenance.model_copy(
                update={
                    "source_hash": hashlib.sha256(
                        evidence_bytes(item.content)
                    ).hexdigest()
                }
            )
        }
    )
    assert measured_review(altered, state) is None
