"""Investigation CLI and host actions use the same persisted application."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from eda_ai_client import EdaAiClient, EdaAiError
from eda_toolkits.inputs import SnapshotExecutionClient
from openroad_platform_client import KernelClient
from pydantic import TypeAdapter

from query_agent.adapters.investigation.analysis import ToolkitAnalysis
from query_agent.adapters.investigation.data import ScopedDataReads
from query_agent.adapters.investigation.questions import StoredQuestions
from query_agent.adapters.investigation.scope import bind_run, resolve_requests
from query_agent.adapters.investigation.skills import InstalledInvestigationSkills
from query_agent.adapters.investigation.store import JsonInvestigationStore
from query_agent.adapters.judgment.investigation import JevInvestigationJudgment
from query_agent.adapters.llm.budget import CostLedger
from query_agent.adapters.llm.codex import CodexModel
from query_agent.adapters.llm.codex_host import CodexInvestigationHost
from query_agent.adapters.llm.flash import DeepSeekFlashModel
from query_agent.application.investigation import (
    InvestigationBudgetExceeded,
    InvestigationService,
)
from query_agent.application.investigation_context import fact_content
from query_agent.application.review import measured_review
from query_agent.application.stored_answer import stored_answer
from query_agent.domain.evidence import EvidenceStatus
from query_agent.domain.handoff import BufferPermission, HandoffPackage
from query_agent.domain.investigation import (
    InvestigationBackground,
    InvestigationBudget,
    InvestigationDecision,
    InvestigationState,
)
from query_agent.ports.investigation import InvestigationModel


def service(args: argparse.Namespace) -> InvestigationService:
    root = args.state_root.resolve()
    client = EdaAiClient(args.data_url, kernel_url=args.kernel_url, timeout=30)
    reader = ScopedDataReads(
        client, root / "evidence", KernelClient(args.kernel_url, timeout=30)
    )
    execution = SnapshotExecutionClient(
        args.kernel_url,
        source_client=KernelClient(args.archive_kernel_url)
        if args.archive_kernel_url
        else None,
    )
    model: InvestigationModel | None = None
    judgment = None
    if args.jev:
        if not args.jev_launcher or not args.jev_pricing or not args.cost_ledger:
            raise ValueError("JEV needs launcher, pricing and the shared cost ledger")
        judgment = JevInvestigationJudgment(
            launcher=args.jev_launcher,
            pricing=args.jev_pricing,
            ledger=CostLedger(args.cost_ledger),
            trace_root=root / "judgment-traces",
        )
    if args.model == "codex" and args.codex_mode == "turns":
        model = CodexModel(trace_root=root / "model-traces")
    elif args.model == "flash":
        if args.flash_config is None:
            raise ValueError(
                "Flash needs an explicit config referencing a user-only credential file"
            )
        if args.cost_ledger is None or not args.cost_ledger.is_file():
            raise ValueError("Flash requires an existing shared --cost-ledger")
        model = DeepSeekFlashModel(
            config=args.flash_config,
            max_output_tokens=8192,
            trace_root=root / "model-traces",
            ledger=CostLedger(args.cost_ledger),
        )
    return InvestigationService(
        data=reader,
        planner=StoredQuestions()
        if args.command == "investigate"
        and not args.manual
        and args.output != "context"
        else None,
        analysis=ToolkitAnalysis(client, execution, reader),
        store=JsonInvestigationStore(root / "investigations"),
        skills=InstalledInvestigationSkills(),
        model=model,
        judgment=judgment,
        handoff_permissions=TypeAdapter(
            dict[str, list[BufferPermission]]
        ).validate_json(args.handoff_permissions.read_text())
        if args.handoff_permissions
        else None,
    )


def add_commands(commands: Any) -> None:
    for name in (
        "investigate",
        "resume",
        "context",
        "act",
        "poll",
        "state",
        "evidence",
        "export-handoff",
        "export-professional-context",
        "receive-handoff",
    ):
        parser = commands.add_parser(name)
        parser.add_argument("--data-url", default="http://127.0.0.1:18924")
        parser.add_argument("--kernel-url", default="http://127.0.0.1:18700")
        parser.add_argument("--archive-kernel-url")
        parser.add_argument(
            "--state-root", type=Path, required=name != "receive-handoff"
        )
        parser.add_argument(
            "--model", choices=("codex", "flash", "host"), default="host"
        )
        parser.add_argument("--flash-config", type=Path)
        parser.add_argument("--cost-ledger", type=Path)
        parser.add_argument("--jev", action="store_true")
        parser.add_argument("--jev-launcher", type=Path)
        parser.add_argument("--jev-pricing", type=Path)
        parser.add_argument("--handoff-permissions", type=Path)
        parser.add_argument(
            "--steps", type=int, default=12 if name == "investigate" else None
        )
        parser.add_argument(
            "--codex-mode", choices=("hosted", "turns"), default="turns"
        )
        parser.add_argument(
            "--output",
            choices=("state", "context", "observation", "answer")
            + (("delivery",) if name == "investigate" else ()),
            default="state",
        )
        if name == "investigate":
            parser.add_argument("question")
            parser.add_argument(
                "--context-snapshot",
                help="fixed physical snapshot for a professional delivery",
            )
            parser.add_argument("--objective", help="professional delivery objective")
            parser.add_argument(
                "--package-output",
                type=Path,
                help="write professional context with --output delivery",
            )
            parser.add_argument(
                "--background",
                type=Path,
                help="scoped caller context JSON for unresolved investigations",
            )
            scopes = parser.add_mutually_exclusive_group(required=True)
            scopes.add_argument("--snapshot", action="append")
            scopes.add_argument(
                "--run",
                help="resolve a stored question within one flow run",
            )
            scopes.add_argument("--scope-request", type=Path)
            parser.add_argument("--current", help="selected measurement stage")
            parser.add_argument("--baseline", help="same-run reference stage")
            parser.add_argument("--max-seconds", type=float, default=180)
            parser.add_argument("--max-analyses", type=int, default=2)
            parser.add_argument("--max-tool-calls", type=int, default=32)
            parser.add_argument("--max-read-bytes", type=int, default=262144)
            parser.add_argument("--no-skills", action="store_true")
            mode = parser.add_mutually_exclusive_group()
            mode.add_argument(
                "--prepare-evidence",
                action="store_true",
                help="try one stored read before deeper investigation",
            )
            mode.add_argument(
                "--prepare-review",
                action="store_true",
                help="read initial result evidence for a scoped professional request",
            )
            mode.add_argument(
                "--manual",
                action="store_true",
                help="skip automatic verified stored answers",
            )
        elif name != "receive-handoff":
            parser.add_argument("investigation_id")
        if name == "context":
            parser.add_argument(
                "--opening",
                action="store_true",
                help="show the initial host view for a prepared review",
            )
        if name == "act":
            parser.add_argument("--decision", type=Path, required=True)
        if name == "evidence":
            parser.add_argument("--evidence-id", required=True)
            parser.add_argument("--offset", type=int, default=0)
            parser.add_argument("--max-characters", type=int, default=6000)
        if name in ("export-handoff", "export-professional-context"):
            parser.add_argument("--snapshot", required=True)
            parser.add_argument(
                "--role",
                choices=("eco", "flow", "code"),
                required=name == "export-handoff",
                default="code",
            )
            parser.add_argument("--objective", required=True)
            parser.add_argument("--buffer-permissions", type=Path)
            parser.add_argument("--package-output", type=Path, required=True)
        if name == "receive-handoff":
            parser.add_argument("--package", type=Path, required=True)
            parser.add_argument("--package-sha256", required=True)
            parser.add_argument("--proposal", type=Path, required=True)
            parser.add_argument("--receiver-output", type=Path, required=True)


def answer_view(state: InvestigationState) -> dict[str, Any]:
    """Retain the full claim set for general investigations, omit all traces."""
    view: dict[str, Any] = {
        "investigation_id": state.investigation_id,
        "status": state.status.value,
    }
    if state.answer is None:
        if state.status == "active" and len(state.evidence) == 1:
            item = state.evidence[0]
            facts = fact_content(item)
            if (
                facts
                and not facts["missing_fields"]
                and item.status == EvidenceStatus.SUFFICIENT
            ):
                selectors, observations = facts["selectors"], facts["answer"]
                if (
                    isinstance(selectors, dict)
                    and selectors.get("task") == "measure"
                    and isinstance(observations, dict)
                    and "values" in observations
                ):
                    view["evidence_only"] = dict(
                        observations=observations, receipt=facts["receipt"]
                    )
                elif state.background is not None and (
                    review := measured_review(item, state)
                ):
                    view["evidence_only"] = dict(
                        measurements=review.claim.text,
                        readings=review.readings,
                        measurements_from=item.evidence_id,
                        receipt=facts["receipt"],
                    )
        return {
            **view,
            "answer": None,
            "reason": state.stop_reason,
            "missing": state.missing_evidence,
            "evidence_ids": [e.evidence_id for e in state.evidence],
        }
    answer = state.answer
    if answer.outcome == "answered" and len(state.evidence) == 1:
        item = state.evidence[0]
        facts = fact_content(item)
        stored = (
            stored_answer(item, state.question, state.scopes, StoredQuestions())
            if answer.structured_answer_json is not None
            else None
        )
        if stored is not None and stored.derivation and stored.answer != answer:
            raise ValueError("Stored condition no longer matches its evidence")
        if facts and stored is not None and stored.answer == answer:
            return {
                **view,
                "answer": stored.data,
                **({"derivation": stored.derivation} if stored.derivation else {}),
                "evidence_id": item.evidence_id,
                "receipt": facts["receipt"],
            }
    return {**view, "answer": answer.model_dump(mode="json")}


def run_command(args: argparse.Namespace) -> int:
    if args.command == "receive-handoff":
        from query_agent.adapters.handoff.eco import EcoReceiver

        payload = args.package.read_bytes()
        if hashlib.sha256(payload).hexdigest() != args.package_sha256:
            raise ValueError("handoff package bytes changed after dispatch")
        receiver = EcoReceiver(
            EdaAiClient(args.data_url),
            SnapshotExecutionClient(args.kernel_url),
            args.receiver_output,
        )
        result = receiver.run(
            HandoffPackage.model_validate_json(payload),
            json.loads(args.proposal.read_text()),
        )
        print(json.dumps(result, indent=2))
        return 0
    application = service(args)
    state: InvestigationState
    before_evidence = before_operation = 0
    if args.command == "investigate":
        delivery_args = (args.context_snapshot, args.objective, args.package_output)
        if args.output == "delivery":
            if not all(delivery_args):
                raise ValueError(
                    "delivery requires context snapshot, objective and package output"
                )
            if not args.snapshot or args.context_snapshot not in args.snapshot:
                raise ValueError(
                    "delivery needs its context snapshot in the explicit scope"
                )
            if args.package_output.exists():
                raise ValueError("delivery package already exists")
        elif any(arg is not None for arg in delivery_args):
            raise ValueError("context export options require --output delivery")
        background = (
            InvestigationBackground.model_validate_json(args.background.read_bytes())
            if args.background is not None
            else None
        )
        if args.prepare_review and (
            not args.snapshot or background is None or args.output == "context"
        ):
            raise ValueError(
                "--prepare-review requires --snapshot and --background "
                "with a planned investigation"
            )
        snapshot_ids = args.snapshot
        run_binding = None
        if args.run is not None:
            try:
                run_binding = bind_run(
                    EdaAiClient(args.data_url, timeout=30),
                    args.run,
                    args.question,
                    current=args.current,
                    baseline=args.baseline,
                )
            except (ValueError, EdaAiError) as exc:
                print(
                    json.dumps(
                        dict(status="needs_scope", reason=str(exc), snapshot_ids=[]),
                        ensure_ascii=False,
                    )
                )
                return 2
            snapshot_ids = [scope.snapshot_id for scope in run_binding]
        if args.scope_request is not None:
            resolution = resolve_requests(
                EdaAiClient(args.data_url, timeout=30),
                json.loads(args.scope_request.read_text()),
                question=args.question,
                output=args.state_root / "scope-requests",
            )
            if resolution["status"] != "resolved":
                print(json.dumps(resolution, indent=2))
                return 2
            snapshot_ids = resolution["snapshot_ids"]
        state = application.create(
            args.question,
            snapshot_ids,
            budget=InvestigationBudget(
                max_steps=args.steps,
                max_seconds=args.max_seconds,
                max_analyses=args.max_analyses,
                max_tool_calls=args.max_tool_calls,
                max_read_bytes=args.max_read_bytes,
            ),
            use_skills=not args.no_skills,
            prepare_evidence=args.prepare_evidence,
            prepare_review=args.prepare_review,
            current=args.current,
            baseline=args.baseline,
            run_binding=run_binding,
            background=background,
        )
        if args.model != "host" and state.status not in (
            "answered",
            "stopped",
            "failed",
        ):
            state = run_model(args, application, state)
    else:
        state = application.store.load(args.investigation_id)
        before_evidence, before_operation = len(state.evidence), len(state.operations)
        if args.command == "resume":
            state = run_model(args, application, state)
        elif args.command == "act":
            try:
                state = application.apply(
                    state,
                    InvestigationDecision.model_validate_json(
                        args.decision.read_text()
                    ),
                )
            except InvestigationBudgetExceeded as exc:
                state = application.stop_for_budget(state, exc)
        elif args.command == "poll":
            state = application.poll(state)
        elif args.command == "context":
            print(
                application.observation(state)
                if args.output == "observation"
                else application.context(state, opening=args.opening)
            )
            return 0
        elif args.command == "evidence":
            print(
                json.dumps(
                    application.retrieve_evidence(
                        state,
                        evidence_id=args.evidence_id,
                        offset=args.offset,
                        max_characters=args.max_characters,
                    ),
                    ensure_ascii=False,
                )
            )
            return 0
        elif args.command in ("export-handoff", "export-professional-context"):
            permissions = (
                [
                    BufferPermission.model_validate(item)
                    for item in json.loads(args.buffer_permissions.read_text())
                ]
                if args.buffer_permissions
                else []
            )
            package = application.export_handoff(
                state,
                snapshot_id=args.snapshot,
                role="code"
                if args.command == "export-professional-context"
                else args.role,
                objective=args.objective,
                permissions=permissions,
            )
            if args.command == "export-professional-context":
                from query_agent.application.professional import professional_context

                context = professional_context(state, package)
                args.package_output.parent.mkdir(parents=True, exist_ok=True)
                args.package_output.write_text(context.model_dump_json(indent=2) + "\n")
                print(context.model_dump_json(indent=2))
                return 0
            args.package_output.parent.mkdir(parents=True, exist_ok=True)
            args.package_output.write_text(package.model_dump_json(indent=2) + "\n")
            print(package.model_dump_json(indent=2))
            return 0
    if args.output in ("answer", "delivery"):
        view = answer_view(state)
        if args.output == "delivery":
            # Capture the answer and its citations before the export adds
            # the input inventory to the investigation's evidence.
            view.update(
                scopes=[s.model_dump(mode="json") for s in state.scopes],
                evidence=[e.evidence_id for e in state.evidence],
                stop_reason=state.stop_reason,
            )
            if "receipt" in view:
                view["fact_packet"] = state.evidence[0].content
            if (
                state.answer is not None
                and state.evidence
                and state.status not in ("failed", "stopped")
            ):
                from query_agent.application.professional import professional_context

                package = application.export_handoff(
                    state,
                    snapshot_id=args.context_snapshot,
                    role="code",
                    objective=args.objective,
                    permissions=[],
                )
                result = professional_context(state, package)
                args.package_output.parent.mkdir(parents=True, exist_ok=True)
                with args.package_output.open("x", encoding="utf-8") as file:
                    file.write(result.model_dump_json(indent=2) + "\n")
        print(json.dumps(view, ensure_ascii=False, separators=(",", ":")))
        return 0 if state.status not in ("failed", "stopped") else 1
    if args.output == "observation":
        print(
            application.observation(
                state, after_evidence=before_evidence, after_operation=before_operation
            )
        )
        return 0 if state.status not in ("failed", "stopped") else 1
    print(
        application.context(state)
        if args.output == "context"
        else state.model_dump_json(indent=2)
    )
    return 0 if state.status not in ("failed", "stopped") else 1


def run_model(
    args: argparse.Namespace,
    application: InvestigationService,
    state: InvestigationState,
) -> InvestigationState:
    if args.model == "codex" and args.codex_mode == "hosted":
        options = [
            "--state-root",
            str(args.state_root.resolve()),
            "--data-url",
            args.data_url,
            "--kernel-url",
            args.kernel_url,
            "--model",
            "host",
        ]
        if args.archive_kernel_url:
            options.extend(["--archive-kernel-url", args.archive_kernel_url])
        if args.handoff_permissions:
            options.extend(
                ["--handoff-permissions", str(args.handoff_permissions.resolve())]
            )
        if args.jev:
            options.extend(
                [
                    "--jev",
                    "--jev-launcher",
                    str(args.jev_launcher.resolve()),
                    "--jev-pricing",
                    str(args.jev_pricing.resolve()),
                    "--cost-ledger",
                    str(args.cost_ledger.resolve()),
                ]
            )
        return CodexInvestigationHost(
            trace_root=args.state_root.resolve() / "host-traces",
            program=[sys.executable, "-m", "query_agent"],
            action_options=options,
            state_root=args.state_root,
        ).run(application, state)
    return application.run(
        state.investigation_id,
        max_iterations=args.steps if args.command == "resume" else None,
    )
