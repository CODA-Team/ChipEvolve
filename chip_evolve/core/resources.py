"""Named task budgets and evidence-based capacity checks; EF owns scheduling."""

from __future__ import annotations

import math
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openroad_platform_contracts import ResourceRequest, TaskSpec
from openroad_platform_client import KernelClient

from chip_evolve.core.config import Deployment, write
from chip_evolve.core.contracts import (
    BusinessInputError,
    FileRef,
    SpecialistRequest,
    SpecialistKind,
    Operation,
)
from chip_evolve.core.toolchain import (
    PROFILE_DIRECTORY,
    file_ref,
    profile_document,
    profile_object,
    profile_text,
    load_runtime_profile,
    ref_payload,
    check_ref,
)


@dataclass(frozen=True)
class TaskBudget:
    kind: str
    limits: ResourceRequest
    timeout_seconds: int
    native_threads: int
    source_ref: FileRef


@dataclass(frozen=True)
class CapacitySnapshot:
    kernel_url: str
    budget_cpu_cores: int
    budget_memory_bytes: int
    source: str
    service_identity: str


@dataclass(frozen=True)
class ExecutionPlan:
    profile_ref: FileRef
    policy_ref: FileRef
    budgets: tuple[TaskBudget, ...]
    capacity: CapacitySnapshot


def positive(value: Any, field: str, *, integer: bool = True) -> int | float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or (isinstance(value, float) and not math.isfinite(value))
        or value <= 0
    ):
        raise BusinessInputError(
            "invalid_resource", field, "positive finite number required"
        )
    if integer and not isinstance(value, int):
        raise BusinessInputError("invalid_resource", field, "integer required")
    return value


def preset(kind: str) -> dict[str, int]:
    value = profile_document(PROFILE_DIRECTORY / "resources-v1.json")
    if value.get("schema_version") != "chip-evolve.resources.v1" or not isinstance(
        value.get("presets"), dict
    ):
        raise BusinessInputError(
            "unsupported_resource_schema", "resources", "expected v1"
        )
    presets = profile_object(value["presets"], "presets")
    if kind not in presets:
        raise BusinessInputError(
            "unknown_resource_kind", kind, "named task family required"
        )
    fields = profile_object(presets[kind], "presets." + kind)
    required = {"cpu_cores", "memory_gib", "processes", "seconds", "threads"}
    if not required <= set(fields) or set(fields) - required - {"lto_workers"}:
        raise BusinessInputError(
            "invalid_resource",
            kind,
            "explicit CPU/memory/process/time/thread fields required",
        )
    return {key: int(positive(item, kind + "." + key)) for key, item in fields.items()}


def resolve_budget(
    kind: str,
    *,
    cpu: int | None = None,
    memory_gib: int | None = None,
    processes: int | None = None,
    seconds: int | None = None,
    threads: int | None = None,
) -> TaskBudget:
    defaults = preset(kind)
    cores = int(positive(defaults["cpu_cores"] if cpu is None else cpu, "cpu_cores"))
    memory = int(
        positive(
            defaults["memory_gib"] if memory_gib is None else memory_gib, "memory_gib"
        )
    )
    count = int(
        positive(defaults["processes"] if processes is None else processes, "processes")
    )
    timeout = int(
        positive(defaults["seconds"] if seconds is None else seconds, "timeout_seconds")
    )
    workers = int(positive(cores if threads is None else threads, "native_threads"))
    if (
        kind in {"code-build", "code-variant"}
        and memory < preset("code-build")["memory_gib"]
    ):
        raise BusinessInputError(
            "unqualified_build_budget",
            kind,
            "full LTO requires at least 64 GiB; no qualified smaller build family supplied",
        )
    if kind in {"code-build", "code-variant"} and (
        cores < preset("code-build")["cpu_cores"]
        or count < preset("code-build")["processes"]
    ):
        raise BusinessInputError(
            "unqualified_build_budget",
            kind,
            "full build requires 8 CPU / 2048 processes",
        )
    if workers > cores:
        raise BusinessInputError(
            "resource_threads_exceed_reservation",
            kind,
            "native threads exceed CPU reservation",
        )
    limits = ResourceRequest(
        cpu_cores=cores, memory_bytes=memory << 30, processes=count
    )
    limits.validate()
    return TaskBudget(
        kind,
        limits,
        timeout,
        workers,
        file_ref(PROFILE_DIRECTORY / "resources-v1.json"),
    )


def require_capacity(budget: TaskBudget, capacity: CapacitySnapshot) -> None:
    positive(capacity.budget_cpu_cores, "capacity.cpu_cores")
    positive(capacity.budget_memory_bytes, "capacity.memory_bytes")
    budget.limits.validate()
    if budget.limits.cpu_seconds is not None:
        positive(budget.limits.cpu_seconds, "cpu_seconds", integer=False)
    if budget.limits.cpu_cores is None or budget.limits.memory_bytes is None:
        raise BusinessInputError(
            "unbounded_resource", budget.kind, "explicit CPU and memory required"
        )
    if (
        budget.limits.cpu_cores > capacity.budget_cpu_cores
        or budget.limits.memory_bytes > capacity.budget_memory_bytes
    ):
        raise BusinessInputError(
            "capacity_exceeded",
            budget.kind,
            f"requires {budget.limits.describe()}; instance budget is {capacity.budget_cpu_cores} CPU / {capacity.budget_memory_bytes} bytes",
        )


def read_capacity(deployment: Deployment, client: KernelClient) -> CapacitySnapshot:
    health = client.health()
    if health.get("service") != "kernel" or health.get("status") != "ok":
        raise BusinessInputError("capacity_unverified", "health", "healthy EF required")
    if health.get("capacity") is None:
        raise BusinessInputError(
            "capacity_unverified", "health.capacity", "install the pinned EF gateway"
        )
    state_root = profile_text(health.get("state_root"), "health.state_root")
    expected = deployment.value.get("kernel_state_root")
    if expected is None and "capacity_receipt" in deployment.value:
        # Earlier stack configs have the same execution directory.
        expected = str((deployment.state / "execution").resolve())
    if expected is not None and state_root != expected:
        raise BusinessInputError(
            "capacity_unverified",
            "health.state_root",
            "EF serves another execution state",
        )

    capacity = profile_object(health["capacity"], "health.capacity")
    return CapacitySnapshot(
        deployment.value["kernel_url"],
        int(positive(capacity.get("budget_cpu_cores"), "capacity.cpu_cores")),
        int(positive(capacity.get("budget_memory_bytes"), "capacity.memory_bytes")),
        "kernel_health",
        state_root,
    )


def admit_task(
    deployment: Deployment, client: KernelClient, budget: TaskBudget
) -> CapacitySnapshot:
    load_runtime_profile(deployment)
    check_ref(budget.source_ref)
    capacity = read_capacity(deployment, client)
    require_capacity(budget, capacity)
    return capacity


def frozen_budget(
    path: Path, *, cpu: int | None, memory_gib: int | None, seconds: int | None
) -> TaskBudget:
    """Saved TaskSpec values outrank current defaults; never rewrite their bytes."""
    task = TaskSpec.from_dict(profile_document(path))
    if (
        task.resources is None
        or task.resources.cpu_cores is None
        or task.resources.memory_bytes is None
    ):
        raise BusinessInputError(
            "unbounded_resource", str(path), "saved explicit resource limits required"
        )
    limits = task.resources.to_dict()
    if cpu is not None:
        limits["cpu_cores"] = int(positive(cpu, "cpu_cores"))
    if memory_gib is not None:
        limits["memory_bytes"] = int(positive(memory_gib, "memory_gib")) << 30
    selected = budget_from_limits(
        "saved-task",
        limits,
        int(
            positive(
                task.timeout_seconds if seconds is None else seconds, "timeout_seconds"
            )
        ),
    )
    return TaskBudget(
        selected.kind,
        selected.limits,
        selected.timeout_seconds,
        selected.native_threads,
        file_ref(path),
    )


def plan_execution(
    deployment: Deployment,
    design_id: str,
    budgets: tuple[TaskBudget, ...],
    client: KernelClient | None = None,
) -> ExecutionPlan:
    profile = load_runtime_profile(deployment)
    kernel = (
        client
        if client is not None
        else KernelClient(deployment.value["kernel_url"], timeout=60)
    )
    capacity = read_capacity(deployment, kernel)
    for budget in budgets:
        check_ref(budget.source_ref)
        require_capacity(budget, capacity)
    return ExecutionPlan(profile.origin, profile.policy, budgets, capacity)


def bind_execution_plan(plan: ExecutionPlan, experiment: Path) -> None:
    check_ref(plan.profile_ref)
    check_ref(plan.policy_ref)
    value = {
        "schema_version": "chip-evolve.execution-plan.v1",
        "profile": ref_payload(plan.profile_ref),
        "policy": ref_payload(plan.policy_ref),
        "budgets": [
            {
                "kind": budget.kind,
                "limits": budget.limits.to_dict(),
                "timeout_seconds": budget.timeout_seconds,
                "native_threads": budget.native_threads,
            }
            for budget in plan.budgets
        ],
        "capacity": {
            "kernel_url": plan.capacity.kernel_url,
            "source": plan.capacity.source,
            "cpu_cores": plan.capacity.budget_cpu_cores,
            "memory_bytes": plan.capacity.budget_memory_bytes,
            "service_identity": plan.capacity.service_identity,
        },
    }
    path = experiment / "execution-plan.json"
    if path.exists():
        if profile_document(path) != value:
            raise BusinessInputError(
                "execution_plan_changed", str(path), "frozen plan differs"
            )
        return
    write(path, value)


def orfs_budget(deployment: Deployment, design_id: str, seconds: int) -> TaskBudget:
    configured = deployment.design(design_id).get("orfs_execution", {})
    defaults = preset("orfs")
    return resolve_budget(
        "orfs",
        cpu=int(
            positive(
                configured.get("cpu_cores", defaults["cpu_cores"]), "orfs.cpu_cores"
            )
        ),
        memory_gib=int(
            positive(
                configured.get("memory_gib", defaults["memory_gib"]), "orfs.memory_gib"
            )
        ),
        seconds=seconds,
    )


def budget_from_limits(
    kind: str, value: dict[str, Any], seconds: int, *, threads: int | None = None
) -> TaskBudget:
    limits = ResourceRequest.from_dict(value)
    if (
        limits.cpu_cores is None
        or limits.memory_bytes is None
        or limits.processes is None
    ):
        raise BusinessInputError(
            "unbounded_resource", kind, "CPU, memory and process threshold required"
        )
    effective = (
        max(limits.cpu_cores, int(positive(threads, "threads")))
        if threads is not None
        else limits.cpu_cores
    )
    memory = limits.memory_bytes
    process_count = limits.processes
    limits = ResourceRequest(
        cpu_seconds=limits.cpu_seconds,
        cpu_cores=effective,
        memory_bytes=memory,
        processes=process_count,
    )
    if limits.cpu_seconds is not None:
        positive(limits.cpu_seconds, "cpu_seconds", integer=False)
    if kind in {"code-build", "code-variant"} and (
        memory < preset("code-build")["memory_gib"] << 30
        or effective < preset("code-build")["cpu_cores"]
        or process_count < preset("code-build")["processes"]
    ):
        raise BusinessInputError(
            "unqualified_build_budget",
            kind,
            "full LTO budget requires 64 GiB / 8 CPU / 2048 processes; smaller variants need separately qualified evidence",
        )
    return TaskBudget(
        kind,
        limits,
        int(positive(seconds, "timeout_seconds")),
        int(positive(threads, "native_threads")) if threads is not None else effective,
        file_ref(PROFILE_DIRECTORY / "resources-v1.json"),
    )


def native_budgets(
    capability: SpecialistKind,
    profile: dict[str, Any],
    seconds: int,
    *,
    operation: Operation = "evolve",
    code_source: bool = False,
    threads: int | Mapping[str, int] | None = None,
) -> tuple[TaskBudget, ...]:
    if capability == "flow":
        cores = int(positive(profile.get("threads"), "flow.threads"))
        base = {"cpu_cores": cores, **profile["resources"]}
        stages = [
            base,
            *[
                {**base, **value}
                for value in profile.get("stage_resources", {}).values()
            ],
        ]
        return tuple(
            budget_from_limits(
                "flow-stage", value, profile["stage_timeout_seconds"], threads=cores
            )
            for value in stages
        )
    if capability == "eco":
        return (
            resolve_budget(
                "eco-session",
                cpu=int(positive(profile.get("cpu_cores"), "eco.cpu_cores")),
                memory_gib=int(positive(profile.get("memory_gib"), "eco.memory_gib")),
                seconds=int(
                    positive(profile.get("timeout_seconds"), "eco.timeout_seconds")
                ),
            ),
        )
    configured = profile["resources"]
    active = ["physical"]
    if capability == "goal":
        active.append("analysis")
    # Goal evaluates in a private build workspace even for replay. DPL's
    # framework and prebuilt replay use the existing qualified installation.
    if capability == "goal" or operation == "evolve" or code_source:
        active.extend(["build", "variant_build"])
    result: list[TaskBudget] = []
    families = {
        "build": "code-build",
        "variant_build": "code-variant",
        "physical": "code-physical",
        "analysis": "code-analysis",
    }
    for name in active:
        if name in configured:
            limits = configured[name]
        elif name == "variant_build":
            limits = configured["build"]
        else:
            limits = resolve_budget(families[name]).limits.to_dict()
        result.append(
            budget_from_limits(
                families[name],
                limits,
                seconds,
                threads=(threads.get(name) if isinstance(threads, Mapping) else threads)
                if name in {"physical", "build", "variant_build"}
                else None,
            )
        )
    return tuple(result)


def specialist_budgets(
    deployment: Deployment, request: SpecialistRequest
) -> tuple[TaskBudget, ...]:
    binding = deployment.value["professional"][request.capability]
    if request.capability == "flow":
        settings = binding.get("execution", {})
        defaults = preset("flow-stage")
        profile = {
            "threads": settings.get("threads", defaults["cpu_cores"]),
            "resources": {
                "memory_bytes": settings.get("memory_gib", defaults["memory_gib"])
                << 30,
                "processes": defaults["processes"],
            },
            "stage_timeout_seconds": settings.get(
                "stage_timeout_seconds", defaults["seconds"]
            ),
            "stage_resources": {
                name: {"memory_bytes": memory << 30}
                for name, memory in settings.get("stage_memory_gib", {}).items()
            },
        }
    elif request.capability == "eco":
        profile = {
            "cpu_cores": deployment.design(request.design)
            .get("orfs_execution", {})
            .get("cpu_cores", preset("orfs")["cpu_cores"]),
            "memory_gib": binding.get(
                "session_memory_gib", preset("eco-session")["memory_gib"]
            ),
            "timeout_seconds": request.seconds,
        }
    else:
        profile = json.loads(Path(binding["profile_template"]).read_text())
        profile["resources"]["physical"] = {
            "cpu_cores": profile["resources"]
            .get("physical", profile["resources"].get("build", {}))
            .get("cpu_cores", preset("code-physical")["cpu_cores"]),
            "memory_bytes": binding.get(
                "physical_memory_gib", preset("code-physical")["memory_gib"]
            )
            << 30,
            "processes": preset("code-physical")["processes"],
        }
    budgets = native_budgets(
        request.capability,
        profile,
        request.seconds,
        operation=request.operation,
        code_source=request.code_source is not None,
    )
    design = deployment.design(request.design)
    facts = design.get("fact_execution", {})
    common = (
        resolve_budget("specialist-input"),
        resolve_budget(
            "design-export",
            memory_gib=facts.get("memory_gib", preset("design-export")["memory_gib"]),
            seconds=facts.get("timeout_seconds", preset("design-export")["seconds"]),
        ),
    )
    if request.capability == "flow":
        # The existing deterministic Flow replay recipe explicitly runs eight threads.
        # Admit that real downstream requirement before starting native/model search.
        common += (
            resolve_budget(
                "flow-replay",
                memory_gib=design.get("orfs_execution", {}).get(
                    "memory_gib", preset("flow-replay")["memory_gib"]
                ),
                seconds=request.seconds,
            ),
        )
    return budgets + common


def ensure_specialist_plan(
    deployment: Deployment, request: SpecialistRequest, experiment: Path
) -> None:
    plan = plan_execution(
        deployment, request.design, specialist_budgets(deployment, request)
    )
    path = experiment / "execution-plan.json"
    if path.exists():
        # Keep the original receipt after checking the currently available capacity.
        saved = profile_document(path)
        expected_budgets = [
            {
                "kind": budget.kind,
                "limits": budget.limits.to_dict(),
                "timeout_seconds": budget.timeout_seconds,
                "native_threads": budget.native_threads,
            }
            for budget in plan.budgets
        ]
        if (
            saved.get("profile") != ref_payload(plan.profile_ref)
            or saved.get("policy") != ref_payload(plan.policy_ref)
            or saved.get("budgets") != expected_budgets
        ):
            raise BusinessInputError(
                "execution_plan_changed", str(path), "profile or policy differs"
            )
        return
    bind_execution_plan(plan, experiment)


def admit_native_profile(
    deployment: Deployment,
    request: SpecialistRequest,
    profile: dict[str, Any],
    *,
    threads: int | Mapping[str, int] | None = None,
) -> None:
    budgets = native_budgets(
        request.capability,
        profile,
        request.seconds,
        operation=request.operation,
        code_source=request.code_source is not None,
        threads=threads,
    )
    plan_execution(deployment, request.design, budgets)
