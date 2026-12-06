"""Native ORFS and common physical facts, parameterized by design bindings."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any

from eda_toolkits.objectives import (
    SCHEMA,
    condition_id,
    objective_id,
    verify_conditions,
)

from chip_evolve.core.artifact_inputs import (
    extract_archive_member,
    flatten_archive,
    placement_archive,
    read_archive_json,
    registered_archive,
    verify_stage_archive,
)
from chip_evolve.core.config import Deployment, read, write
from chip_evolve.core.jobs import Jobs, digest
from chip_evolve.core.resources import TaskBudget, measurement_budget, preset
from chip_evolve.core.result_io import count, parse_constraints, parse_metrics
from chip_evolve.core.runtime import container
from chip_evolve.core.toolchain import layout_paths
from chip_evolve.facts.design_facts import publish
from chip_evolve.facts.flow_recipe import (
    flow_source,
    inherit_prepared_source,
    require_make_paths,
    tool_profile,
)


def verify_measurement_conditions(
    deployment: Deployment, design_id: str, objective: Path, sdc: Path
) -> None:
    """Bind the selected environment to the frozen goal, ignoring file location."""
    goal = read(objective)
    verify_conditions(goal, sdc=sdc)
    if goal["design_id"] != design_id:
        raise ValueError("Measurement objective belongs to another design")
    design, expected = deployment.design(design_id), goal["conditions"]
    libraries = design["libraries"]
    hashes = [digest(Path(row["path"])) for row in libraries]
    if hashes != [row["sha256"] for row in libraries]:
        raise ValueError("Frozen design libraries changed")
    actual = {
        "libraries": sorted(hashes),
        "corner": design.get("corner"),
        "clock_period_ns": design.get("clock_period_ns"),
        "toolchain": deployment.value.get("toolchain"),
    }
    expected = {
        **expected,
        "libraries": sorted(row["sha256"] for row in expected["libraries"]),
    }
    different = [
        name
        for name, value in actual.items()
        if name in expected and value != expected[name]
    ]
    if different:
        raise ValueError(
            "Measurement conditions differ from the shared objective: "
            + ", ".join(different)
        )


def qualify(
    jobs: Jobs,
    odb: Path,
    parent: str,
    objective: Path,
    pdk: Path,
    *,
    fact_modes: tuple[str, ...] = ("opendb", "orfs", "opensta"),
    preserve_routing: bool = False,
    native_route_drc: int | None = None,
    preserve_global_route: bool = False,
    write_result: bool = True,
) -> dict[str, Any]:
    """Complete GRT checkpoints, or extract facts from an already routed state."""
    design = jobs.deployment.design(jobs.design_id)
    resources = design.get("orfs_execution", {})
    threads = resources.get("cpu_cores", preset("orfs")["cpu_cores"])
    verify_measurement_conditions(
        jobs.deployment, jobs.design_id, objective, Path(design["sdc"])
    )
    set_rc, rcx_rules = pdk / "setRC.tcl", pdk / "rcx_patterns.rules"
    rcx_model = (
        {"set_rc_sha256": digest(set_rc), "rcx_rules_sha256": digest(rcx_rules)}
        if set_rc.is_file() and rcx_rules.is_file()
        else None
    )
    output = jobs.experiment / "qualification"
    output.mkdir(exist_ok=True)
    script = output / "route.tcl"
    script.write_text(
        "\n".join(
            [
                *[f"read_liberty {{{row['path']}}}" for row in design["libraries"]],
                f"read_db {{{odb}}}",
                f"read_sdc {{{design['sdc']}}}",
                f"source {{{set_rc}}}",
                *(
                    [
                        "set signal_wire_count 0",
                        "set unrouted_signal_net_count 0",
                        "foreach net [[ord::get_db_block] getNets] {",
                        "    if {[$net getSigType] in {POWER GROUND}} { continue }",
                        "    if {[$net getWire] ne {NULL}} {",
                        "        incr signal_wire_count",
                        "    } elseif {[llength [$net getITerms]] + [llength [$net getBTerms]] > 1} {",
                        "        incr unrouted_signal_net_count",
                        "    }",
                        "}",
                        "utl::metric_integer platform__signal_wire_count $signal_wire_count",
                        "utl::metric_integer platform__unrouted_signal_net_count $unrouted_signal_net_count",
                        'if {$signal_wire_count == 0} { error "Routed delivery requires existing signal wires" }',
                        'if {$unrouted_signal_net_count > 0} { error "Routed delivery has unrouted multi-pin signal nets" }',
                        f"drt::check_drc -output_file {{{output / 'drc.rpt'}}}",
                        "utl::metric_integer route__drc_errors [[[ord::get_db_block] findMarkerCategory DRC] getMarkerCount]",
                    ]
                    if preserve_routing
                    else [
                        "remove_fillers",
                        "foreach net [[ord::get_db_block] getNets] { if {[$net getSigType] ni {POWER GROUND}} { set wire [$net getWire]; if {$wire ne {NULL}} { odb::dbWire_destroy $wire } } }",
                        *(
                            [
                                "set guide_count 0; foreach net [[ord::get_db_block] getNets] {incr guide_count [llength [$net getGuides]]}",
                                "if {$guide_count == 0} {error {Native GRT delivery requires saved routing guides}}",
                            ]
                            if preserve_global_route
                            else [
                                "set_routing_layers -signal "
                                + design.get("signal_layers", "M2-M7")
                                + " -clock "
                                + design.get("clock_layers", "M2-M7"),
                                "global_route -congestion_iterations 50",
                            ]
                        ),
                        f"detailed_route -output_drc {{{output / 'drc.rpt'}}}",
                    ]
                ),
                "define_process_corner -ext_model_index 0 X",
                f"extract_parasitics -ext_model_file {{{rcx_rules}}}",
                f"write_spef {{{output / 'final.spef'}}}",
                f"write_db {{{output / 'final.odb'}}}",
                "exit",
            ]
        )
        + "\n"
    )
    record = jobs.command(
        "qualification",
        container(
            jobs.deployment,
            [
                jobs.deployment.value["tools"]["openroad"],
                "-threads",
                str(threads),
                "-metrics",
                str(output / "native-metrics.json"),
                "-exit",
                str(script),
            ],
        ),
        capture=[
            odb,
            script,
            output / "final.odb",
            output / "final.spef",
            output / "native-metrics.json",
            output / "drc.rpt",
        ],
        parent=parent,
        objective=objective,
        cpu=threads,
        memory_gib=resources.get("memory_gib", preset("orfs")["memory_gib"]),
        seconds=resources.get("timeout_seconds", preset("orfs")["seconds"]),
        kind="orfs",
    )
    metrics = read(output / "native-metrics.json")
    if preserve_routing:
        unrouted = count(
            metrics.get("platform__unrouted_signal_net_count"),
            "$.qualification.platform__unrouted_signal_net_count",
        )
        if unrouted:
            raise ValueError("Routed delivery has unrouted multi-pin signal nets")
    measured = measure(
        jobs,
        "common",
        output / "final.odb",
        output / "final.spef",
        Path(design["sdc"]),
        record["run"]["run_id"],
        objective,
        rcx_model=rcx_model,
    )
    measured.update(
        route_drc=native_route_drc
        if preserve_routing
        else metrics["route__drc_errors"],
        qualification={
            "input_odb_sha256": digest(odb),
            "producer_run_id": parent,
            "full_drt_rcx": True,
            "drc_method": "native_detailed_route_receipt"
            if preserve_routing
            else "independent_detailed_route",
        },
    )
    if preserve_routing:
        standalone_drc_markers = metrics["route__drc_errors"]
        measured["qualification"].update(
            routing_action="preserved_native_detailed_route",
            standalone_drc_markers=standalone_drc_markers,
            route_drc_method="original native detailed-route counter",
            drc_disagreement=standalone_drc_markers != native_route_drc,
        )
    elif preserve_global_route:
        measured["qualification"]["routing_action"] = "consumed_native_global_route"
    return publish(jobs, measured, modes=fact_modes, write_result=write_result)


def baseline(
    deployment: Deployment,
    design_id: str,
    experiment: Path,
    seconds: int,
    *,
    objective: Path | None = None,
) -> dict[str, Any]:
    design = deployment.design(design_id)
    resources = design.get("orfs_execution", {})
    cores = resources.get("cpu_cores", preset("orfs")["cpu_cores"])
    if objective:
        verify_measurement_conditions(
            deployment, design_id, objective, Path(design["sdc"])
        )
    jobs = Jobs(deployment, design_id, experiment)
    config = experiment / "inputs/design.mk"
    config.parent.mkdir(exist_ok=True)
    config.write_text(
        (
            Path(design["orfs_config_template"]).read_text()
            if design.get("orfs_config_template")
            else ("include " + layout_paths()["flow_root"] + "/")
            + design["orfs_config"]
            + "\n"
        )
        + design.get("baseline_overrides", "")
    )
    inputs = {
        "adapter": "orfs_flow",
        "orfs_image": deployment.value["runtime"]["image"],
        "design_config": design["orfs_config"],
        "config_path": "inputs/design.mk",
        "sdc_path": "inputs/design.sdc",
        "revision_id": experiment.name,
        "threads": cores,
    }
    staged = [
        {"source": str(config), "destination": "inputs/design.mk"},
        {"source": design["sdc"], "destination": "inputs/design.sdc"},
    ]
    # Explicit source scripts are frozen inputs, just like the SDC and libraries.
    staged += design.get("flow_dependencies", [])
    inputs["liberty_paths"] = []
    for i, lib in enumerate(design["libraries"]):
        destination = "inputs/libraries/" + str(i) + "-" + Path(lib["path"]).name
        staged.append({"source": lib["path"], "destination": destination})
        inputs["liberty_paths"].append(destination)
    result = jobs.submit(
        "orfs",
        inputs,
        staged,
        seconds=seconds,
        cpu=cores,
        memory_gib=resources.get("memory_gib", preset("orfs")["memory_gib"]),
        kind="orfs",
    )
    archive = experiment / "orfs.zip"
    jobs.materialize(result, "flow_archive", archive)
    files: dict[str, Path] = {}
    refs = {}
    for suffix, kind in {
        "odb": "raw_design_database",
        "sdc": "raw_constraints",
        "spef": "raw_parasitics",
        "v": "raw_netlist",
        "def": "raw_layout",
    }.items():
        file = experiment / "native" / ("6_final." + suffix)
        refs[suffix] = jobs.materialize(result, kind, file, suffix="/6_final." + suffix)
        files[suffix] = file
    write(
        experiment / "native-inputs.json",
        {"run_id": result["run"]["run_id"], "archive": str(archive), "artifacts": refs},
    )
    measured = measure(
        jobs,
        "common",
        files["odb"],
        files["spef"],
        Path(design["sdc"]),
        result["run"]["run_id"],
        objective,
    )
    with zipfile.ZipFile(archive) as bundle:
        route_name = next(
            name for name in bundle.namelist() if name.endswith("/5_2_route.json")
        )
        route = read_archive_json(bundle, route_name)
    measured["route_drc"] = route["detailedroute__route__drc_errors"]
    parse_metrics(measured["metrics"])
    count(measured["route_drc"], "$.route_drc")
    goal = objective or freeze_goal(deployment, design_id, experiment, measured)
    measured["objective"] = str(goal)
    # This is the same measured fact, now bound to the baseline-derived limits.
    annotate(measured, read(goal))
    write(experiment / "measurement.json", measured)
    return publish(jobs, measured)


def freeze_goal(
    deployment: Deployment, design_id: str, experiment: Path, measured: dict[str, Any]
) -> Path:
    design = deployment.design(design_id)
    metrics = measured["metrics"]
    goal = {
        "schema_version": SCHEMA,
        "design_id": design_id,
        "reference_run_id": measured["run_id"],
        "conditions": {
            "toolchain": deployment.value["toolchain"],
            "libraries": design["libraries"],
            "sdc": {"path": design["sdc"], "sha256": digest(Path(design["sdc"]))},
            "corner": design["corner"],
            "clock_period_ns": design["clock_period_ns"],
            "propagated_clock": True,
            "analysis": "post_route",
            "parasitics": "full detailed-route extracted SPEF for each candidate",
            "units": {"time": "ns", "power": "W", "area": "um^2"},
        },
        "constraints": {
            "setup_tns_ns_min": 0,
            "hold_tns_ns_min": 0,
            "max_slew_violations": 0,
            "max_cap_violations": 0,
            "placement_violations": 0,
            "route_drc": 0,
            "power_total_w_max": metrics["finish__power__total"],
            "cell_area_um2_max": metrics["finish__design__instance__area"],
            "core_area_um2_max": metrics["finish__design__core__area"],
            "die_area_um2_max": metrics["finish__design__die__area"],
        },
    }
    goal["constraints"].update(design.get("goal_limits", {}))
    parse_constraints(goal["constraints"])
    goal["objective_id"] = objective_id(goal)
    path = experiment / "objective.json"
    write(path, goal)
    return path


def annotate(measured: dict[str, Any], goal: dict[str, Any]) -> None:
    measured["objective_id"] = goal["objective_id"]
    measured["condition_id"] = condition_id(goal)
    measured["conditions"].update(
        objective_id=goal["objective_id"], condition_id=condition_id(goal)
    )
    write(
        Path(measured["files"]["metrics"]),
        {
            "metrics": measured["metrics"],
            "metric_context": {
                "corner": goal["conditions"]["corner"],
                "analysis": "post_route",
                "authoritative_source": "common native OpenROAD routed-checkpoint measurement",
                "evaluation_conditions": measured["conditions"],
            },
        },
    )


def measurement_key(key: str, budget: TaskBudget) -> str:
    """Keep legacy task names and give changed reservations their own tasks."""
    if budget.limits.memory_bytes != 8 << 30:
        key += "-m" + str(budget.limits.memory_bytes >> 30)
    if budget.timeout_seconds != 300:
        key += "-t" + str(budget.timeout_seconds)
    if budget.native_threads != 2:
        key += "-j" + str(budget.native_threads)
    return key


def measure(
    jobs: Jobs,
    key: str,
    odb: Path,
    spef: Path,
    sdc: Path,
    parent: str,
    objective: Path | None = None,
    *,
    rcx_model: dict[str, str] | None = None,
) -> dict[str, Any]:
    deployment = jobs.deployment
    design = deployment.design(jobs.design_id)
    budget = measurement_budget(design)
    key = measurement_key(key, budget)
    if objective:
        verify_measurement_conditions(deployment, jobs.design_id, objective, sdc)
    folder = jobs.experiment / key
    identity = {
        "parent": parent,
        "files": {str(p): digest(p) for p in (odb, spef, sdc)},
        "objective": str(objective) if objective else None,
    }
    saved = folder / "measurement-inputs.json"
    if saved.exists() and read(saved) != identity:
        raise ValueError("A saved measurement cannot change inputs")
    folder.mkdir(exist_ok=True)
    write(saved, identity)
    script = folder / "measure.tcl"
    libraries = [Path(row["path"]) for row in design["libraries"]]
    if not objective and any(
        digest(path) != row["sha256"]
        for path, row in zip(libraries, design["libraries"], strict=True)
    ):
        raise ValueError("Frozen design libraries changed")
    generated = (
        "\n".join(
            [
                *[f"read_liberty {{{p}}}" for p in libraries],
                f"read_db {{{odb}}}",
                f"read_sdc {{{sdc}}}",
                "set_cmd_units -time ns -power W -distance um",
                f"read_spef {{{spef}}}",
                "set_propagated_clock [all_clocks]",
                "check_placement -verbose",
                "report_units",
                "report_clock_properties [all_clocks]",
                "report_power -digits 10",
                "utl::metric_float finish__timing__setup__tns [total_negative_slack -max]",
                "utl::metric_float finish__timing__setup__ws [worst_slack -max]",
                "utl::metric_float finish__timing__hold__tns [total_negative_slack -min]",
                "utl::metric_float finish__timing__hold__ws [worst_slack -min]",
                "utl::metric_integer finish__timing__drv__max_slew [sta::max_slew_violation_count]",
                "utl::metric_integer finish__timing__drv__max_cap [sta::max_capacitance_violation_count]",
                # The native report initializes CheckFanouts before its count API.
                "report_check_types -max_fanout -violators",
                "utl::metric_integer finish__timing__drv__max_fanout [sta::max_fanout_violation_count]",
                "utl::metric_float finish__design__instance__area [expr {[rsz::design_area] * 1e12}]",
                "set block [ord::get_db_block]",
                "set scale [$block getDbUnitsPerMicron]",
                "foreach {kind rect} [list core [$block getCoreArea] die [$block getDieArea]] { utl::metric_float finish__design__${kind}__area [expr {[$rect dx]*double([$rect dy])/$scale/$scale}] }",
                f"write_db {{{folder / 'final.odb'}}}",
                f"write_def {{{folder / 'final.def'}}}",
                f"write_verilog {{{folder / 'final.v'}}}",
                "set_cmd_units -time ps",
                f"write_sdc {{{folder / 'serialized.sdc'}}}",
                f"set fd [open {{{folder / 'serialized.sdc'}}} r]",
                "set text [read $fd]; close $fd",
                f"set fd [open {{{folder / 'final.sdc'}}} w]",
                'puts $fd "set_cmd_units -time ps"',
                "puts -nonewline $fd $text; close $fd",
                "exit",
            ]
        )
        + "\n"
    )
    if not (
        script.exists() and (jobs.experiment / "jobs" / key / "task.json").exists()
    ):
        # Keep the original Tcl for dispatched/cached measurements. A legacy
        # result's missing fanout fact remains unknown; do not invent zero.
        script.write_text(generated)
    result = jobs.command(
        key,
        container(
            deployment,
            [
                deployment.value["tools"]["openroad"],
                "-threads",
                str(budget.native_threads),
                "-metrics",
                str(folder / "native-metrics.json"),
                "-exit",
                str(script),
            ],
        ),
        capture=[
            odb,
            spef,
            sdc,
            script,
            folder / "final.odb",
            folder / "final.sdc",
            folder / "final.def",
            folder / "final.v",
            folder / "native-metrics.json",
        ],
        parent=parent,
        cpu=budget.limits.cpu_cores,
        memory_gib=budget.limits.memory_bytes >> 30,
        seconds=budget.timeout_seconds,
        objective=objective,
        analysis_parent=(
            read(jobs.experiment / "jobs" / key / "task.json")
            .get("labels", {})
            .get("analysis_of_run_id")
            if (jobs.experiment / "jobs" / key / "task.json").exists()
            else parent
        ),
        kind="physical-facts",
    )
    log = jobs.log(result, folder / "execution.log")
    totals = re.findall(
        r"^Total\s+([\deE.+-]+)\s+([\deE.+-]+)\s+([\deE.+-]+)\s+([\deE.+-]+)",
        log,
        re.MULTILINE,
    )
    if len(totals) != 1:
        raise ValueError("Need one native authoritative power total")
    metrics = read(folder / "native-metrics.json")
    metrics.update(
        finish__power__total=float(totals[0][3]),
        run__flow__platform__time_units="1ns",
        run__flow__platform__power_units="1W",
        run__flow__platform__distance_units="1um",
    )
    files = {
        suffix: str(folder / ("final." + suffix))
        for suffix in ("odb", "sdc", "v", "def")
    }
    files.update(spef=str(spef), metrics=str(folder / "metrics.json"))
    measured = {
        "run_id": result["run"]["run_id"],
        "physical_run_id": parent,
        "design_id": jobs.design_id,
        "metrics": metrics,
        "files": files,
        "conditions": {
            "corner": design["corner"],
            "clock_period_ns": design["clock_period_ns"],
            "sdc_sha256": digest(sdc),
            "library_sha256": sorted(row["sha256"] for row in design["libraries"]),
            "toolchain": deployment.value["toolchain"],
            "propagated_clock": True,
            "parasitics": "full-route SPEF of this candidate",
            "units": {"time": "ns", "power": "W", "area": "um^2"},
            **({"rcx_model": rcx_model} if rcx_model is not None else {}),
        },
    }
    if objective:
        measured["objective"] = str(objective)
        annotate(measured, read(objective))
    write(folder / "measurement.json", measured)
    return measured


def resume_layout(
    jobs: Jobs,
    placement: Path,
    frame: dict[str, Any],
    objective: Path,
    producer: str,
    *,
    fact_modes: tuple[str, ...] = ("opendb", "orfs", "opensta"),
    write_result: bool = True,
) -> dict[str, Any]:
    deployment = jobs.deployment
    design = deployment.design(jobs.design_id)
    require_make_paths(jobs.experiment)
    archive_path = registered_archive(jobs, frame)["path"]
    flat = jobs.experiment / "source-checkpoint.zip"
    if not flat.exists():
        flatten_archive(Path(archive_path), flat)
    source = jobs.experiment / "source"
    if not source.exists():
        if frame.get("flow_recipe"):
            source = inherit_prepared_source(frame, jobs.experiment)
        else:
            source = flow_source(deployment, jobs.experiment, design_id=jobs.design_id)
    profile = tool_profile(deployment, source, jobs.experiment)
    config = jobs.experiment / "resume.mk"
    if frame.get("native_config"):
        config.write_text(
            Path(frame["native_config"])
            .read_text()
            .replace(frame["native_flow_dir"], str(source / "flow"))
        )
    else:
        config.write_text(
            "include " + str(source / "flow" / design["orfs_config"]) + "\n"
        )
    stage_sdc = Path(design["sdc"])
    if frame.get("flow_recipe"):
        # The native stage constraint belongs to the actual physical parent.
        # Replacing it with the global measurement SDC can undo the tuned clock
        # and change the units consumed by modern physical scripts.
        stage_sdc = jobs.experiment / "placement-source.sdc"
        with zipfile.ZipFile(flat) as bundle:
            extract_archive_member(bundle, "flow/results/3_place.sdc", stage_sdc)
    checkpoint = jobs.experiment / "placement.zip"
    if not checkpoint.exists():
        placement_archive(flat, placement, checkpoint, stage_sdc)
    sha = digest(placement)
    parent = producer
    record = None
    resources = design.get("orfs_execution", {})
    threads = resources.get("cpu_cores", preset("orfs")["cpu_cores"])
    for phase in ("cts", "route_finish"):
        record = jobs.submit(
            phase,
            {
                "adapter": "a2_stage",
                "stage": phase,
                "threads": threads,
                "profile_path": "inputs/profile.json",
                "config_path": "inputs/config.mk",
                "sdc_path": "inputs/design.sdc",
                "checkpoint_path": "inputs/checkpoint.zip",
            },
            [
                {"source": str(p), "destination": "inputs/" + name}
                for p, name in [
                    (profile, "profile.json"),
                    (config, "config.mk"),
                    (stage_sdc, "design.sdc"),
                    (checkpoint, "checkpoint.zip"),
                ]
            ],
            parent=parent,
            objective=objective,
            cpu=threads,
            memory_gib=resources.get("memory_gib", preset("orfs")["memory_gib"]),
            kind="orfs",
        )
        checkpoint = jobs.experiment / (phase + ".zip")
        jobs.materialize(record, "flow_archive", checkpoint)
        consumed = verify_stage_archive(checkpoint, sha, phase)
        write(
            jobs.experiment / (phase + "-consumption.json"),
            {
                "run_id": record["run"]["run_id"],
                "placement_sha256": sha,
                "read_db": consumed,
            },
        )
        parent = record["run"]["run_id"]
    assert record is not None
    files = {}
    for suffix, kind in {
        "odb": "raw_design_database",
        "spef": "raw_parasitics",
    }.items():
        file = jobs.experiment / ("6_final." + suffix)
        jobs.materialize(record, kind, file, suffix="/6_final." + suffix)
        files[suffix] = file
    measured = measure(
        jobs,
        "common",
        files["odb"],
        files["spef"],
        Path(design["sdc"]),
        parent,
        objective,
    )
    with zipfile.ZipFile(checkpoint) as bundle:
        route = read_archive_json(bundle, "flow/logs/5_2_route.json")
    measured.update(
        route_drc=route["detailedroute__route__drc_errors"],
        flow_archive=str(checkpoint),
    )
    if frame.get("flow_recipe"):
        measured.update(
            flow_recipe=frame["flow_recipe"],
            native_config=str(config),
            native_flow_dir=str(source / "flow"),
            placement_source_sdc_sha256=digest(stage_sdc),
        )
    return publish(jobs, measured, modes=fact_modes, write_result=write_result)
