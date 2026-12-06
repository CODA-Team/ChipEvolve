"""Bind Flow inputs, dispatch the native controller and deliver its outputs."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from chip_evolve.core.clock import flow_sdc
from chip_evolve.core.config import Deployment, read, write
from chip_evolve.core.contracts import (
    BusinessInputError,
    DiagnosisContextRef,
    ObjectiveRef,
    PhysicalResult,
    SpecialistReply,
    SpecialistRequest,
)
from chip_evolve.core.native_process import invoke
from chip_evolve.core.resources import (
    admit_native_profile,
    ensure_specialist_plan,
    preset,
)
from chip_evolve.core.result_io import (
    check_specialist_call,
    load_objective_ref,
    specialist_reply,
    wire_object,
)
from chip_evolve.facts.flow_recipe import flow_source, tool_profile
from chip_evolve.facts.source_snapshot import environment, inventory
from chip_evolve.workflow.flow_delivery import collect_completed


def run_flow(
    deployment: Deployment,
    request: SpecialistRequest,
    experiment: Path,
    source: PhysicalResult,
    objective: ObjectiveRef,
    context: DiagnosisContextRef,
) -> SpecialistReply:
    """Typed specialist boundary; native wire handling remains in its adapter."""
    check_specialist_call("flow", request, source, objective, context)
    from chip_evolve.core.artifact_inputs import require_dispatch_inputs

    require_dispatch_inputs(source, request.capability, request.flow_recipe)
    ensure_specialist_plan(deployment, request, experiment)
    _run_flow_transport(
        deployment,
        request,
        experiment,
        wire_object(source.wire),
        objective.path,
        context.path,
        source.origin.path,
    )
    return specialist_reply("flow", experiment / "result.json")


def _run_flow_transport(
    deployment: Deployment,
    args: SpecialistRequest,
    experiment: Path,
    frame: dict[str, Any],
    objective: Path,
    context: Path,
    source_path: Path,
) -> dict[str, Any]:
    design = deployment.design(args.design)
    raw_binding = deployment.value["professional"]["flow"]
    overrides = args.strategy_overrides
    binding = {**raw_binding, **overrides}
    flow_objective = binding.get("objective", "TNS_EVAL")
    selection = binding.get("selection", "gwtw")
    agentic = binding.get("agentic", True)
    fresh = binding.get("fresh", True)
    no_llm = binding.get("no_llm", False)
    if "predictor" in overrides:
        predictor = overrides["predictor"]
    elif "predictor" in raw_binding and "objective" not in overrides:
        predictor = raw_binding["predictor"]
    else:
        predictor = flow_objective == "TNS_EVAL"
    if predictor and flow_objective != "TNS_EVAL":
        raise BusinessInputError(
            "invalid_strategy",
            "$.strategy.predictor",
            "predictor=true requires objective=TNS_EVAL",
        )
    if no_llm and not agentic:
        raise BusinessInputError(
            "invalid_strategy",
            "$.strategy.no_llm",
            "no_llm=true requires agentic=true",
        )
    if (
        "weight_wl" in binding or "weight_ecp" in binding
    ) and flow_objective != "combo":
        raise BusinessInputError(
            "invalid_strategy",
            "$.strategy.objective",
            "weight_wl/weight_ecp require objective=combo",
        )
    extra_args = binding.get("extra_args", [])
    if not isinstance(extra_args, list) or any(
        not isinstance(arg, str) for arg in extra_args
    ):
        raise ValueError("Flow extra_args must be a list of native argument strings")
    execution = binding.get("execution", {})
    seed = binding.get("seed", 42)
    if type(seed) is not int or seed < 0:
        raise ValueError("Flow seed must be a nonnegative integer")
    threads = execution.get("threads", preset("flow-stage")["threads"])
    memory_gib = execution.get("memory_gib", preset("flow-stage")["memory_gib"])
    stage_seconds = execution.get(
        "stage_timeout_seconds", preset("flow-stage")["seconds"]
    )
    clean_quota = execution.get("clean_identity_quota")
    if clean_quota is not None and (type(clean_quota) is not int or clean_quota < 1):
        raise ValueError("Flow clean_identity_quota must be a positive integer")
    for field, value in (
        ("threads", threads),
        ("memory_gib", memory_gib),
        ("stage_timeout_seconds", stage_seconds),
    ):
        if type(value) is not int or value <= 0:
            raise ValueError("Flow execution " + field + " must be a positive integer")
    stage_memory = execution.get("stage_memory_gib", {})
    stages = {"place", "cts", "route_finish", "eval_place", "eval_cts", "eval_final"}
    if not isinstance(stage_memory, dict) or any(
        stage not in stages or type(memory) is not int or memory <= 0
        for stage, memory in stage_memory.items()
    ):
        raise ValueError(
            "Flow execution stage_memory_gib needs valid stages and positive integers"
        )
    source_mode = args.flow_recipe == "source"
    if source_mode:
        from chip_evolve.facts.flow_recipe import prepare_native_source

        source = prepare_native_source(deployment, source_path, experiment)
    else:
        source = flow_source(deployment, experiment, design_id=args.design)
    if clean_quota is not None:
        policy_path = source / "flow/drp_config.json"
        policy = read(policy_path)
        policy["gwtw"]["clean_identity_quota"] = clean_quota
        write(policy_path, policy)
    config_dir = source / "flow/designs" / design["platform"] / design["nickname"]
    # Use OpenSTA's unit-explicit serialization and expose the same clock as
    # the native tuner's variable. All remaining constraints stay verbatim.
    sdc_path = (
        Path(read(experiment / "recipe.json")["sdc"])
        if source_mode
        else Path(frame["files"]["sdc"])
    )
    sdc = flow_sdc(
        sdc_path.read_text(),
        design["clock_period_ns"],
        time_unit="ps" if design["platform"] == "asap7" else "ns",
    )
    sdc_template = config_dir / "constraint.sdc"
    sdc_template.write_text(sdc)
    if (design["platform"], design["nickname"]) == ("asap7", "jpeg"):
        # Pinned Flow stages read this filename directly for ASAP7 JPEG.
        sdc_template = config_dir / "jpeg_encoder15_7nm.sdc"
        sdc_template.write_text(sdc)
    profile = tool_profile(deployment, source, experiment)
    wrappers = experiment / "identity-tools"
    wrappers.mkdir()
    declared = read(profile)["toolchain"]["binaries"]
    for name in ("openroad", "yosys"):
        target = wrappers / name
        target.write_text(
            '#!/bin/sh\ncase "$1" in -version|-V|--version) printf "%s\\n" "'
            + name
            + " sha256="
            + declared[name]["sha256"]
            + '";; *) exit 1;; esac\n'
        )
        target.chmod(0o755)
    (source / "config/env.local.sh").write_text(
        "export OPENROAD_EXE="
        + str(wrappers / "openroad")
        + "\nexport YOSYS_EXE="
        + str(wrappers / "yosys")
        + "\n"
    )
    settings = experiment / "platform.json"
    write(
        settings,
        {
            "kernel_url": deployment.value["kernel_url"],
            "data_url": deployment.value["data_url"],
            "state_root": str(experiment / "platform-state"),
            "profile_path": str(profile),
            "threads": threads,
            "timeout_seconds": args.seconds,
            "stage_timeout_seconds": stage_seconds,
            "deadline_epoch": time.time() + args.seconds,
            "resources": {
                "memory_bytes": memory_gib << 30,
                "processes": preset("flow-stage")["processes"],
            },
            **(
                {
                    "stage_resources": {
                        stage: {
                            "memory_bytes": memory << 30,
                            "processes": preset("flow-stage")["processes"],
                        }
                        for stage, memory in stage_memory.items()
                    }
                }
                if stage_memory
                else {}
            ),
        },
    )
    admit_native_profile(deployment, args, read(settings))
    env = environment(objective, context)
    env["PATH"] = (
        str(Path(deployment.value["professional"]["flow"]["python"]).parent)
        + os.pathsep
        + env["PATH"]
    )
    env.update(
        CHIP_EVOLVE_DESIGN_ID=args.design,
        DRP_EXECUTION_BACKEND="platform",
        DRP_PLATFORM_CONFIG=str(settings),
        DRP_LLM_TRANSPORT="codex",
        DRP_CODEX_AUDIT_DIR=str(experiment / "model-audit"),
        DRP_SDC_TEMPLATE=str(sdc_template),
    )
    if source_mode:
        env["DRP_SOURCE_PARAMETERS"] = str(experiment / "baseline-parameters.json")
        identity = inventory(source)
        identity.pop("prepared-files.json", None)
        write(source / "prepared-files.json", identity)
    command = [
        "bash",
        "run.sh",
        "-p",
        design["platform"],
        "-d",
        design["nickname"],
        "-i",
        str(args.rounds),
        "-r",
        str(args.candidates),
        "--cpus",
        str(threads),
        "--timeout",
        str(stage_seconds) + "s",
    ]
    strategy_flags: list[str] = []
    for key, flag, value in (
        ("objective", "-o", flow_objective),
        ("selection", "-s", selection),
        ("seed", "--seed", seed),
        ("num_kill", "-k", binding.get("num_kill")),
        (
            "max_concurrent_runs",
            "--max-concurrent-runs",
            binding.get("max_concurrent_runs"),
        ),
        ("weight_wl", "--weight-wl", binding.get("weight_wl")),
        ("weight_ecp", "--weight-ecp", binding.get("weight_ecp")),
    ):
        if value is not None:
            target = strategy_flags if key in overrides else command
            target.extend([flag, str(value)])
    disabled = set()
    for key, enabled, short, long in (
        ("agentic", agentic, "-A", "--agentic"),
        ("no_llm", no_llm, "-N", "--no-llm"),
        ("predictor", predictor, "-P", "--predictor"),
        ("fresh", fresh, "-F", "--fresh"),
    ):
        overridden = key in overrides or (
            key == "predictor" and "objective" in overrides
        )
        if enabled:
            (strategy_flags if overridden else command).append(short)
        elif overridden:
            # The native parser only has enable switches.
            disabled.update((short, long))
    command.extend(arg for arg in extra_args if arg not in disabled)
    command.extend(strategy_flags)
    invoke(command, source, env, experiment, args.seconds)
    return collect_flow(deployment, args.design, experiment, objective)


def collect_flow(
    deployment: Deployment, design_id: str, experiment: Path, objective: Path
) -> dict[str, Any]:
    """Compatibility wire output from the guarded Flow delivery owner."""
    return wire_object(
        collect_completed(
            deployment, design_id, experiment, load_objective_ref(objective)
        ).wire
    )
