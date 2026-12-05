"""Business command handlers for the Codex entry point."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from chip_evolve.core.command_requests import (
    CandidateFactsCommand,
    CollectFlowCommand,
    CompareCommand,
    ContinueGoalCommand,
    DesignCommand,
    DiagnoseCommand,
    NormalizedRunCommand,
    ResultCommand,
    ResumeCommand,
    RunCommand,
    SelectCommand,
    ValidateCommand,
    WatchCommand,
)
from chip_evolve.core.config import Deployment, business_lock, read, write
from chip_evolve.core.contracts import (
    BusinessInputError,
    Capability,
    DeliveryState,
    ExecutionState,
    FileRef,
    JSONObject,
    JSONValue,
    NativeCheckpoint,
    ObjectiveRef,
    PhysicalResult,
)
from chip_evolve.core.lifecycle import WorkPending
from chip_evolve.core.resources import (
    bind_execution_plan,
    orfs_budget,
    plan_execution,
    specialist_budgets,
)
from chip_evolve.core.result_io import (
    delivery_state,
    execution_state,
    file_ref,
    freeze,
    load_context_ref,
    load_objective_ref,
    load_physical_result,
    load_physical_source,
    load_result,
    load_single_result,
    object_at,
    sequence,
    text,
    wire_object,
)
from chip_evolve.workflow import professional


def candidates(deployment: Deployment, args: CandidateFactsCommand) -> int:
    from chip_evolve.workflow.candidate_facts import build_candidate_facts

    design_id = load_single_result(args.reference).design_id
    experiment = deployment.experiment(design_id, args.key)
    write(
        experiment / "request.json",
        {
            "design": design_id,
            "capability": "candidate-facts",
            "reference": str(args.reference.resolve()),
            "results": [str(p.resolve()) for p in args.result],
        },
    )
    with business_lock(experiment):
        try:
            brief = build_candidate_facts(
                deployment,
                args.reference.resolve(),
                [p.resolve() for p in args.result],
                experiment,
            )
        except WorkPending:
            raise
        except Exception as error:
            write(
                experiment / "status.json",
                {
                    "status": "failed",
                    "error_type": type(error).__name__,
                    "detail": str(error),
                },
            )
            raise
        write(experiment / "status.json", {"status": "succeeded"})
    print(
        json.dumps(
            {"brief": str(brief), "receipt": str(experiment / "facts-receipt.json")}
        )
    )
    return 0


def resume(deployment: Deployment, args: ResumeCommand) -> int:
    from chip_evolve.workflow.recovery import recover

    experiment = deployment.state / "experiments" / args.design / args.key
    with business_lock(experiment):
        result = recover(deployment, args.design, args.key)
    print(
        json.dumps(
            {
                "result": str(experiment / "result.json"),
                "run_id": result.get("run_id"),
                "candidate_results": result.get("candidate_results", []),
                "native_candidate_evidence": result.get("native_candidate_evidence"),
            }
        )
    )
    return 0


def continue_goal(deployment: Deployment, args: ContinueGoalCommand) -> int:
    from chip_evolve.workflow.continuation import run as continue_goal

    design_id = load_physical_result(args.result).design_id
    experiment = deployment.state / "experiments" / design_id / args.key
    try:
        result = continue_goal(
            deployment,
            args.result.resolve().parent,
            args.context.resolve(),
            args.key,
            args.seconds,
        )
    except WorkPending:
        raise
    except Exception as error:
        if experiment.exists():
            write(
                experiment / "status.json",
                {
                    "status": "failed",
                    "error_type": type(error).__name__,
                    "detail": str(error),
                },
            )
        raise
    print(
        json.dumps(
            {
                "result": str(experiment / "result.json"),
                "run_id": result["run_id"],
                "metrics": result["metrics"],
                "native_candidate_evidence": result.get("native_candidate_evidence"),
            }
        )
    )
    return 0


def validate(deployment: Deployment, args: ValidateCommand) -> int:
    from chip_evolve.workflow.validation import validate

    receipt = validate(
        deployment, args.result.resolve(), args.against.resolve(), args.key
    )
    print(json.dumps(receipt))
    return 0 if receipt["passed"] else 2


def compare(deployment: Deployment, args: CompareCommand) -> int:
    from chip_evolve.core.comparison_facts import compare_results

    print(
        json.dumps(
            compare_results(
                load_physical_result(args.against), load_physical_result(args.result)
            )
        )
    )
    return 0


def collect_flow(deployment: Deployment, args: CollectFlowCommand) -> int:
    from chip_evolve.workflow.recovery import recover_flow

    experiment = deployment.state / "experiments" / args.design / args.key
    path, result = recover_flow(
        deployment,
        args.design,
        experiment,
        allow_failed_evidence=args.allow_failed_evidence,
    )
    if path == experiment / "result.json":
        write(
            experiment / "delivery-recovery.json",
            {"status": "succeeded", "result": str(path)},
        )
    print(
        json.dumps(
            {
                "result": str(path),
                "execution_state": result["execution_state"],
                "candidate_results": result["candidate_results"],
            }
        )
    )
    return 0


def watch(deployment: Deployment, args: WatchCommand) -> int:
    from chip_evolve.core.jobs import Jobs
    from chip_evolve.core.lifecycle import observe

    client = Jobs(deployment, args.design, deployment.state).client
    run = client.run(args.run_id)
    if run["design_id"] != args.design:
        raise ValueError("Run belongs to another design")
    print(json.dumps(observe(client, run, worker_stale=120), ensure_ascii=False))
    return 0


def status(deployment: Deployment, args: DesignCommand) -> int:
    from chip_evolve.core.jobs import Jobs
    from chip_evolve.core.progress import experiment_status, flow_progress

    client = Jobs(deployment, args.design, deployment.state).client
    rows = []
    design_root = deployment.state / "experiments" / args.design
    paths = set(design_root.glob("*/request.json")) | set(
        design_root.glob("*/validation-request.json")
    )
    for path in sorted(paths):
        result = path.parent / "result.json"
        current = experiment_status(path.parent)
        rows.append(
            {
                "experiment": path.parent.name,
                "capability": read(path).get("capability", "validation"),
                "status": current,
                "result": str(result) if result.exists() else None,
                "lifecycle": [
                    {
                        "receipt": str(p),
                        **{
                            key: state[key]
                            for key in (
                                "phase",
                                "status",
                                "state",
                                "run_id",
                                "reason",
                                "waiting_for",
                                "identity",
                            )
                            if key in state
                        },
                    }
                    for pattern in (
                        "jobs/*/lifecycle.json",
                        "imports/*.json",
                        "logic/jobs/*/lifecycle.json",
                        "replay/jobs/*/lifecycle.json",
                        "replay/imports/*.json",
                    )
                    for p in sorted(path.parent.glob(pattern))
                    for state in [read(p)]
                    if state.get("status") not in {"succeeded", "completed"}
                ],
            }
        )
        progress = flow_progress(client, path.parent)
        if progress is not None:
            rows[-1]["native_progress"] = progress
    active = [
        {
            "run_id": row["run_id"],
            "task_id": row["task_id"],
            "status": row["status"],
        }
        for phase in ("queued", "running")
        for row in client.runs(design_id=args.design, status=phase)
    ]
    print(
        json.dumps(
            {
                "design_id": args.design,
                "experiments": rows,
                "active_eda_jobs": active,
            },
            ensure_ascii=False,
        )
    )
    return 0


@dataclass(frozen=True)
class _RunBinding:
    command: NormalizedRunCommand
    environment: FileRef | None
    image_sha256: str | None
    has_runtime: bool


@dataclass(frozen=True)
class _BaselineRun(_RunBinding):
    objective: ObjectiveRef | None


@dataclass(frozen=True)
class _ReplayRun(_RunBinding):
    source: PhysicalResult | NativeCheckpoint
    objective: ObjectiveRef | None


@dataclass(frozen=True)
class _SpecialistRun(_RunBinding):
    inputs: professional.SpecialistPreflight


PreparedRun: TypeAlias = _BaselineRun | _ReplayRun | _SpecialistRun


@dataclass(frozen=True)
class RunNotice:
    """CLI transport projection; not another Result or a fabricated file origin."""

    result: Path
    design_id: str
    capability: Capability
    run_id: str | None
    metrics: JSONObject | None
    candidate_results: tuple[JSONValue, ...]
    native_candidate_evidence: JSONObject | None
    execution_state: ExecutionState
    delivery_state: DeliveryState

    def to_wire(self) -> dict[str, JSONValue]:
        return {
            "result": str(self.result),
            "design_id": self.design_id,
            "capability": self.capability,
            "run_id": self.run_id,
            "metrics": self.metrics,
            "execution_state": self.execution_state,
            "delivery_state": self.delivery_state,
            "candidate_results": list(self.candidate_results),
            "native_candidate_evidence": self.native_candidate_evidence,
        }


def _inspect_run(deployment: Deployment, args: RunCommand) -> PreparedRun:
    configured = deployment.value.get("qualified_environments", {}).get(args.design)
    command = args.normalized(Path(configured) if configured else None)
    if command.capability == "orfs":
        source = load_physical_source(command.source) if command.source else None
        objective = load_objective_ref(command.objective) if command.objective else None
        if command.context:
            load_context_ref(command.context)
        specialist = None
    else:
        specialist = professional.inspect_inputs(deployment, command)
        source, objective = None, None
    environment = None
    if command.environment:
        from chip_evolve.workflow.environment import check_environment

        environment = file_ref(command.environment)
        check_environment(
            deployment,
            command.environment,
            command.design,
            command.capability,
            command.source,
            command.flow_recipe,
        )
        if file_ref(command.environment) != environment:
            raise BusinessInputError(
                "changed_input",
                "$.environment",
                "environment changed during qualification",
            )
    elif deployment.value.get("runtime") and deployment.value.get("toolchain", {}).get(
        "image_sha256"
    ):
        from chip_evolve.workflow.environment import verify_runtime_image

        verify_runtime_image(deployment)
    image = deployment.value.get("toolchain", {}).get("image_sha256")
    binding = (command, environment, image, bool(deployment.value.get("runtime")))
    if specialist is not None:
        return _SpecialistRun(*binding, specialist)
    if command.operation == "replay":
        if source is None:
            raise BusinessInputError(
                "missing_field", "$.source", "ORFS replay requires a source"
            )
        return _ReplayRun(*binding, source, objective)
    return _BaselineRun(*binding, objective)


def _open_run(deployment: Deployment, prepared: PreparedRun) -> Path:
    command = prepared.command
    if (
        prepared.environment
        and file_ref(prepared.environment.path) != prepared.environment
    ):
        raise BusinessInputError(
            "changed_input", "$.environment", "environment changed after preflight"
        )
    experiment = deployment.experiment(command.design, command.key)
    request = command.to_wire()
    if prepared.environment:
        request["environment_sha256"] = prepared.environment.sha256
    if prepared.has_runtime:
        request["image_sha256"] = prepared.image_sha256
    write(experiment / "request.json", request)
    return experiment


def _notice(value: object, prepared: PreparedRun, experiment: Path) -> RunNotice:
    """Project original wire values without rewriting a measured result."""
    row = object_at(freeze(value), "$.run.output")
    return RunNotice(
        experiment / "result.json",
        prepared.command.design,
        prepared.command.capability,
        text(row["run_id"], "$.run.output.run_id")
        if row.get("run_id") is not None
        else None,
        object_at(row["metrics"], "$.run.output.metrics")
        if row.get("metrics") is not None
        else None,
        sequence(row.get("candidate_results", []), "$.run.output.candidate_results"),
        object_at(
            row["native_candidate_evidence"], "$.run.output.native_candidate_evidence"
        )
        if row.get("native_candidate_evidence") is not None
        else None,
        execution_state(row.get("execution_state", "succeeded")),
        delivery_state(row.get("delivery_state", "completed")),
    )


def _execute_run(
    deployment: Deployment, prepared: PreparedRun, experiment: Path
) -> RunNotice:
    command = prepared.command
    with business_lock(experiment):
        try:
            if isinstance(prepared, _BaselineRun):
                from chip_evolve.execution.physical import baseline

                result = baseline(
                    deployment,
                    command.design,
                    experiment,
                    command.seconds,
                    objective=prepared.objective.path if prepared.objective else None,
                )
            elif isinstance(prepared, _ReplayRun):
                from chip_evolve.execution.native_physical import repair

                result = repair(
                    deployment,
                    command.design,
                    experiment,
                    prepared.source.origin.path,
                    command.seconds,
                    objective=prepared.objective.path if prepared.objective else None,
                )
            else:
                inputs = professional.prepare_inputs(
                    deployment, prepared.inputs, experiment
                )
                reply = professional.dispatch_prepared(deployment, inputs, experiment)
                result = wire_object(reply.output.wire)
            notice = _notice(result, prepared, experiment)
            write(experiment / "status.json", {"status": "succeeded"})
        except WorkPending:
            raise
        except Exception as error:
            write(
                experiment / "status.json",
                {
                    "status": "failed",
                    "error_type": type(error).__name__,
                    "detail": str(error),
                },
            )
            raise
    return notice


def run_experiment(deployment: Deployment, args: RunCommand) -> int:
    prepared = _inspect_run(deployment, args)
    budgets = (
        specialist_budgets(deployment, prepared.inputs.request)
        if isinstance(prepared, _SpecialistRun)
        else (
            orfs_budget(deployment, prepared.command.design, prepared.command.seconds),
        )
    )
    execution_plan = plan_execution(deployment, prepared.command.design, budgets)
    experiment = _open_run(deployment, prepared)
    bind_execution_plan(execution_plan, experiment)
    notice = _execute_run(deployment, prepared, experiment)
    print(json.dumps(wire_object(notice.to_wire())))
    return 0


def diagnose(deployment: Deployment, args: DiagnoseCommand) -> int:
    from chip_evolve.workflow.diagnosis import diagnose

    print(
        json.dumps(
            diagnose(
                deployment,
                args.result.resolve(),
                args.question,
                args.seconds,
                args.steps,
                against=args.against,
                analyses=args.analyses,
            )
        )
    )
    return 0


def select(deployment: Deployment, args: SelectCommand) -> int:
    from chip_evolve.core.selection import select_result

    print(
        json.dumps(
            select_result(
                deployment,
                load_single_result(args.result.resolve()),
                args.reason,
                validation=args.validation.resolve(),
            )
        )
    )
    return 0


def show(deployment: Deployment, args: ResultCommand) -> int:
    result = wire_object(load_result(args.result).wire)
    if result.get("schema_version") == "chip-evolve.candidate-delivery.v1":
        print(json.dumps(result, indent=2))
        return 0
    print(
        json.dumps(
            {
                key: result.get(key)
                for key in [
                    "design_id",
                    "run_id",
                    "physical_run_id",
                    "objective_id",
                    "condition_id",
                    "metrics",
                    "snapshot_ids",
                ]
            },
            indent=2,
        )
    )
    return 0
