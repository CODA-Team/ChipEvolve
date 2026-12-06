"""Deliver the existing Query investigation and its cited context to professionals."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any
from uuid import uuid4

from eda_toolkits.objectives import condition_id, load_objective, prompt_context
from openroad_platform_client import KernelClient

from chip_evolve.core.command_requests import QUERY_ANALYSES, QUERY_STEPS
from chip_evolve.core.config import Deployment, read, write
from chip_evolve.core.jobs import digest
from chip_evolve.core.result_io import (
    identifier,
    load_context_ref,
    read_document,
    required,
    wire_object,
)
from chip_evolve.core.runtime import require_codex


def identity_bindings(
    deployment: Deployment, frame: dict[str, Any], reference: dict[str, Any] | None
) -> dict[str, Any]:
    """Assign roles from explicit inputs and retained records, never model prose."""
    retained_path = deployment.state / "designs" / frame["design_id"] / "incumbent.json"
    retained = read(retained_path) if retained_path.exists() else None
    retained_verified = (
        retained
        and retained.get("objective_id") == frame["objective_id"]
        and retained.get("condition_id") == frame["condition_id"]
        and Path(retained["result"]).is_file()
        and retained.get("result_sha256") == digest(Path(retained["result"]))
    )
    return {
        "source": {"run_id": frame["run_id"], "design_id": frame["design_id"]},
        "reference": (
            {
                "run_id": reference["run_id"],
                "design_id": reference["design_id"],
            }
            if reference
            else None
        ),
        "retained": (
            {"run_id": retained["run_id"], "result": retained["result"]}
            if retained is not None and retained_verified
            else None
        ),
        "authority": "Roles are input identities, not conclusions inferred from the natural-language answer. Null means no verified binding was provided.",
    }


def scoped_analysis_references(
    deployment: Deployment, frames: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Expose existing scoped evidence without widening investigation access."""
    client = KernelClient(deployment.value["kernel_url"], timeout=60)
    references = []
    for frame in frames:
        offset = 0
        while rows := client.runs(
            analysis_of_run_id=frame["run_id"],
            run_type="analysis",
            limit=100,
            offset=offset,
        ):
            for row in rows:
                if row["status"] != "succeeded":
                    continue
                artifacts = [
                    {
                        key: artifact[key]
                        for key in (
                            "artifact_id",
                            "kind",
                            "store_key",
                            "sha256",
                            "size_bytes",
                        )
                    }
                    for artifact in client.artifacts(row["run_id"])
                    if artifact["kind"] == "raw_flow_metadata"
                ]
                if artifacts:
                    references.append(
                        {
                            "analysis_run_id": row["run_id"],
                            "analysis_of_run_id": frame["run_id"],
                            "artifacts": artifacts,
                        }
                    )
            offset += len(rows)
    return references


def diagnose(
    deployment: Deployment,
    result_path: Path,
    question: str,
    seconds: int,
    steps: int = QUERY_STEPS,
    *,
    against: Path | None = None,
    analyses: int = QUERY_ANALYSES,
) -> dict[str, Any]:
    from chip_evolve.core.candidates import result_frame

    if analyses < 0:
        raise ValueError("--analyses must be nonnegative")
    frame = result_frame(result_path)
    objective = load_objective(frame["objective"])
    if (
        objective["objective_id"] != frame["objective_id"]
        or objective["design_id"] != frame["design_id"]
        or condition_id(objective) != frame["condition_id"]
    ):
        raise ValueError(
            "Query objective does not match the measured design/conditions"
        )
    query = deployment.value.get("query", {})
    model = query.get("model", "codex")
    if model == "codex":
        require_codex()
    from chip_evolve.facts.design_facts import ensure

    baseline = None
    if against:
        from eda_toolkits.objectives import require_same_conditions

        baseline = read(against)
        require_same_conditions(baseline, frame)
        if baseline["design_id"] != frame["design_id"]:
            raise ValueError("Diagnosis comparison needs the same design")
        baseline = ensure(deployment, against, baseline)
    frame = ensure(deployment, result_path, frame)
    question += (
        "\nAuthoritative business requirements supplied by the caller, not measured "
        "design facts. The frozen objective content and measurement binding were "
        "verified before this investigation:" + prompt_context(objective)
    )
    from chip_evolve.core.comparison_facts import professional_facts

    question += "\nPrepared professional/final facts: " + json.dumps(
        professional_facts(frame), ensure_ascii=False
    )
    question += (
        "\nProfessional receiver capabilities: "
        "Flow (A2-ORFO) searches 14-D staged ORFS recipe knobs across Place/CTS/Route "
        "(utilization, padding, density, DPO, CTS clustering, routing layer adjustments, clock) "
        "with selectable objectives (TNS_EVAL, ecp, wl, combo), selection policies (gwtw, elitist), "
        "and agentic/predictor/no_llm modes — it does not edit RTL or OpenROAD C++; "
        "DPLEvolve edits OpenROAD detailed-placement C++ mechanisms under src/dpl_evolve/ "
        "(legalization, DPO, mirroring, legalizer-to-DPO handoff; start_kind: framework, diamond, "
        "default_negotiation) to improve legal HPWL and displacement; "
        "GoalEvolve edits bounded OpenROAD optimization C++ mechanisms under src/rsz and src/rmp "
        "(sizing, VT selection, buffering, power recovery, logic restructuring; promotion_policy: "
        "strict_evidence or power_first; repository_graph on/off), not design RTL or dpl_evolve; "
        "TimingECOAgent applies 5 post-route local Tcl ECO primitives (eco_resize_gate incl. VT swap, "
        "eco_insert_buffer, eco_remove_buffer, eco_clone_gate, eco_clone_gate_worst_half) and never "
        "edits flops, latches, clock cells, macros, IOs, or dont_touch cells. "
        "Map recommendations to these actual capabilities and suggest concrete native strategies "
        "when supported by evidence. A diagnosis does not expand the native edit scope or replace "
        "original scoring."
        " TimingECOAgent can report all path groups (path_group=all by default, or specific groups "
        "such as reg2reg/reg2out); check whether "
        "an action can affect the actual failing group, including register-to-output paths. "
        "Native TimingECOAgent is dispatched separately by ChipEvolve using the exported "
        "professional context. The investigation's propose_handoff(role=eco) targets only "
        "the built-in per-cell buffer_eco receiver; its BufferPermission requirements "
        "apply to that receiver. Assess native TimingECOAgent applicability from actual "
        "paths and its existing primitives, and leave dispatch/acceptance to the caller. "
        "A buffer-receiver permission refusal is not evidence that native TimingECOAgent "
        "is unavailable or unauthorized. Never invent cell/master permissions or execute "
        "design edits during this investigation. "
        "For setup investigation request get_timing_paths with check=setup, sort=slack, "
        "order=worst across all groups. Record order alone is not global worst-slack order."
    )
    snapshots = list(frame["snapshot_ids"].values())
    frames = [frame]
    if baseline is not None:
        frames.append(baseline)
        question += "\nPrepared reference facts: " + json.dumps(
            professional_facts(baseline), ensure_ascii=False
        )
        snapshots = [*baseline["snapshot_ids"].values(), *snapshots]
        question += f"\nFixed baseline run: {baseline['run_id']}; current candidate run: {frame['run_id']}. Compare actual matching conditions and inputs before explaining deltas."
    bindings = identity_bindings(deployment, frame, frames[1] if against else None)
    question += (
        "\nAuthoritative role bindings (do not relabel runs or invent a null retained result): "
        + json.dumps(bindings)
    )
    from chip_evolve.facts.stage_facts import ensure_stage_facts

    for path in ([against] if against else []) + [result_path]:
        ensure_stage_facts(deployment, path)
    references = scoped_analysis_references(deployment, frames)
    if references:
        compact = [
            {
                **row,
                "artifacts": [
                    artifact
                    for artifact in row["artifacts"]
                    if artifact["store_key"].endswith(
                        ("/candidate-brief.json", "/native-stages.json")
                    )
                ],
            }
            for row in references
            if any(
                artifact["store_key"].endswith(
                    ("/candidate-brief.json", "/native-stages.json")
                )
                for artifact in row["artifacts"]
            )
        ]
        if compact:
            question += (
                "\nRead these SDK-verified compact candidate/stage views FIRST. They retain "
                "the frozen constraints, native decisions, final PPA and original "
                "refs. Expand individual candidate details only to resolve a specific "
                "question; do not expand every experiment object: "
                + json.dumps(compact, ensure_ascii=False)
            )
        question += (
            "\nExisting analysis runs already belong to these fixed scopes. Read their "
            "registered raw_flow_metadata artifacts for stage/Teacher evidence; source "
            "parent runs may be outside the scope and are not needed: "
            + json.dumps(references, ensure_ascii=False)
        )
    folder = result_path.parent / "query"
    if folder.exists():
        folder = result_path.parent / ("query-" + uuid4().hex[:8])
    folder.mkdir(exist_ok=False)
    base = [deployment.value["query_python"], "-m", "query_agent"]
    settings = [
        "--state-root",
        str(folder),
        "--data-url",
        deployment.value["data_url"],
        "--kernel-url",
        deployment.value["kernel_url"],
    ]
    environment = dict(
        os.environ,
        NO_PROXY="127.0.0.1,localhost",
        no_proxy="127.0.0.1,localhost",
        PYTHONNOUSERSITE="1",
    )
    command = [
        *base,
        "investigate",
        question,
        *settings,
        "--model",
        model,
        "--codex-mode",
        query.get("codex_mode", "hosted"),
        "--max-seconds",
        str(seconds),
        "--max-analyses",
        str(analyses),
        "--max-tool-calls",
        str(query.get("max_tool_calls", 128)),
        "--max-read-bytes",
        str(query.get("max_read_bytes", 1048576)),
        "--steps",
        str(steps),
    ]
    for snapshot in snapshots:
        command += ["--snapshot", snapshot]
    process = subprocess.run(
        command,
        env=environment,
        capture_output=True,
        text=True,
        timeout=seconds + 60,
        check=False,
    )
    (folder / "driver.stdout").write_text(process.stdout)
    (folder / "driver.stderr").write_text(process.stderr)
    failure = (
        f"Query investigation failed (exit {process.returncode}). Inspect {folder}"
    )
    if process.returncode not in {0, 1, 2}:
        raise RuntimeError(failure)
    try:
        state = json.loads(process.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(failure) from error
    if not isinstance(state, dict) or not isinstance(state.get("scopes"), list):
        raise RuntimeError(failure)
    if not any(
        isinstance(scope, dict)
        and scope.get("design_id") == frame["design_id"]
        and scope.get("run_id") == frame["run_id"]
        for scope in state["scopes"]
    ):
        raise ValueError("Diagnosis belongs to another design")
    if (
        process.returncode == 1
        or state.get("answer") is None
        or not state.get("evidence")
    ):
        raise RuntimeError(
            "Query has no supported final diagnosis: "
            + (state.get("stop_reason") or "no final answer with evidence")
            + "; inspect "
            + str(folder)
        )
    context = folder / "professional-context.json"
    export = [
        *base,
        "export-professional-context",
        state["investigation_id"],
        *settings,
        "--snapshot",
        frame["snapshot_ids"]["opendb"],
        "--objective",
        "Provide cited design facts and native professional optimization mechanisms",
        "--package-output",
        str(context),
    ]
    completed = subprocess.run(
        export, env=environment, capture_output=True, text=True, timeout=60, check=False
    )
    (folder / "export.stdout").write_text(completed.stdout)
    (folder / "export.stderr").write_text(completed.stderr)
    if completed.returncode:
        raise RuntimeError("Professional context export failed; trace retained")
    _, exported = read_document(context)
    value = wire_object(exported)
    query_context_id = identifier(required(exported, "context_id"), "$.context_id")
    write(folder / "query-context-original.json", value)
    value["query_context_id"] = query_context_id
    value["identity_bindings"] = bindings
    value["context_id"] = hashlib.sha256(
        json.dumps(
            {key: item for key, item in value.items() if key != "context_id"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    write(context, value)
    load_context_ref(context)
    receipt = {
        "context": str(context),
        "context_id": value["context_id"],
        "investigation_id": state["investigation_id"],
        "summary": value["summary"],
        "facts": len(value["confirmed_facts"]),
        "hypotheses": len(value["hypotheses"]),
        "limitations": value["limitations"],
        "identity_bindings": bindings,
    }
    write(folder / "receipt.json", receipt)
    write(result_path.parent / "diagnosis.json", receipt)
    return receipt
