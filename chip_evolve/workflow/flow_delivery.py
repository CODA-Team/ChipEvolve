"""Own Flow terminal admission, completed candidate delivery and config recovery."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path
from typing import Any

from chip_evolve.core.artifact_inputs import (
    archive_member_sha256,
    extract_archive_member,
    read_archive_json,
)
from chip_evolve.core.candidates import candidate_row, write_candidate_delivery
from chip_evolve.core.config import Deployment, business_lock, read, write
from chip_evolve.core.contracts import (
    BusinessInputError,
    CandidateCollection,
    ObjectiveRef,
)
from chip_evolve.core.jobs import Jobs, digest
from chip_evolve.core.lifecycle import WorkPending
from chip_evolve.core.resources import measurement_budget
from chip_evolve.core.result_io import (
    count,
    file_ref,
    identifier,
    load_result,
    object_at,
    read_document,
    required,
    text,
)
from chip_evolve.execution.physical import measure, measurement_key
from chip_evolve.facts.design_facts import publish


def _check_objective(design_id: str, objective: ObjectiveRef) -> None:
    if objective.design_id != design_id:
        raise BusinessInputError(
            "identity_mismatch",
            "$.objective.design_id",
            "Flow objective belongs to another design",
        )
    if file_ref(objective.path) != objective.origin:
        raise BusinessInputError(
            "changed_input", "$.objective", "Flow objective changed after loading"
        )


def _summary_path(deployment: Deployment, design_id: str, experiment: Path) -> Path:
    design = deployment.design(design_id)
    return (
        experiment
        / "source/flow/backup_dir"
        / design["platform"]
        / design["nickname"]
        / "llm_usage_summary.json"
    )


def _collection(path: Path) -> CandidateCollection:
    result = load_result(path)
    if not isinstance(result, CandidateCollection):
        raise BusinessInputError(
            "invalid_type", "$", "Flow delivery requires a candidate collection"
        )
    return result


def _matching_campaign(
    experiment: Path, summary: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    _, campaign = read_document(experiment / "platform-state/campaign.json")
    campaign_id = identifier(required(campaign, "campaign_id"), "$.flow.campaign_id")
    summary_id = identifier(
        required(summary, "campaign_id"), "$.flow.summary.campaign_id"
    )
    if campaign_id != summary_id:
        raise ValueError("Flow campaign identity differs from its terminal summary")
    return campaign_id, campaign


def collect_completed(
    deployment: Deployment, design_id: str, experiment: Path, objective: ObjectiveRef
) -> CandidateCollection:
    """Collect only successful native terminal stages; never restart search."""
    _check_objective(design_id, objective)
    lock = experiment / "flow-delivery-lock"
    lock.mkdir(exist_ok=True)
    with business_lock(lock):
        _, summary = read_document(_summary_path(deployment, design_id, experiment))
        if (
            type(summary.get("exit_code")) is not int
            or summary["exit_code"] != 0
            or summary.get("status") not in {"completed", "early_stop"}
        ):
            raise BusinessInputError(
                "invalid_state",
                "$.flow.summary",
                "Collection requires a completed native Flow campaign",
            )
        campaign_id, _ = _matching_campaign(experiment, summary)
        _deliver_candidates(
            deployment, design_id, experiment, objective, campaign_id=campaign_id
        )
        return _collection(experiment / "result.json")


def collect_failed_evidence(
    deployment: Deployment, design_id: str, experiment: Path, objective: ObjectiveRef
) -> CandidateCollection:
    """Own the original business lock before the separate delivery lock."""
    _check_objective(design_id, objective)
    with business_lock(experiment):
        lock = experiment / "flow-delivery-lock"
        lock.mkdir(exist_ok=True)
        with business_lock(lock):
            native = _failed_terminal(deployment, design_id, experiment)
            output = experiment / "completed-evidence"
            try:
                _deliver_candidates(
                    deployment,
                    design_id,
                    experiment,
                    objective,
                    campaign_id=native["campaign_id"],
                    output=output,
                    native_campaign=native,
                )
            except WorkPending as error:
                # The original supervisor status is part of the terminal evidence.
                raise WorkPending({**error.receipt, "evidence_only": True}) from error
            return _collection(output / "result.json")


def collect_with_failed_evidence(
    deployment: Deployment, design_id: str, experiment: Path, objective: ObjectiveRef
) -> CandidateCollection:
    _, summary = read_document(_summary_path(deployment, design_id, experiment))
    if summary.get("status") in ("failed", "running"):
        return collect_failed_evidence(deployment, design_id, experiment, objective)
    return collect_completed(deployment, design_id, experiment, objective)


def _failed_terminal(
    deployment: Deployment, design_id: str, experiment: Path
) -> dict[str, Any]:
    summary_path = _summary_path(deployment, design_id, experiment)
    _, summary = read_document(summary_path)
    campaign_id, campaign = _matching_campaign(experiment, summary)
    status_name = text(required(summary, "status"), "$.flow.summary.status")
    exit_code = required(summary, "exit_code")
    if exit_code is not None and type(exit_code) is not int:
        raise BusinessInputError(
            "invalid_type", "$.flow.summary.exit_code", "integer exit code required"
        )
    owner = object_at(required(campaign, "owner"), "$.flow.owner")
    pid = count(required(owner, "pid"), "$.flow.owner.pid")
    if pid == 0:
        raise BusinessInputError(
            "invalid_identifier", "$.flow.owner.pid", "positive owner PID required"
        )
    ticks = text(required(owner, "start_ticks"), "$.flow.owner.start_ticks")
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except FileNotFoundError:
        fields = []
    if fields and fields[0] != "Z" and fields[19] == ticks:
        raise ValueError("Native Flow owner is still running; no evidence recovery")
    native = {
        key: summary.get(key)
        for key in ("campaign_id", "status", "exit_code", "completed_iterations")
    }
    if status_name != "failed" or exit_code in (None, 0):
        status_path, cleanup_path = (
            experiment / "status.json",
            experiment / "native-frontend-cleanup.json",
        )
        if (
            status_name != "running"
            or exit_code is not None
            or not status_path.is_file()
            or not cleanup_path.is_file()
        ):
            raise ValueError("Completed evidence needs a terminal failed Flow campaign")
        status, cleanup = read(status_path), read(cleanup_path)
        if (
            status.get("status") != "failed"
            or status.get("error_type") != "TimeoutExpired"
            or cleanup.get("status") != "completed"
            or cleanup.get("reason") != "TimeoutExpired"
            or cleanup.get("owner_pid") != pid
        ):
            raise ValueError("Flow timeout lacks matching completed cleanup evidence")
        native.update(
            status="timed_out",
            terminal_evidence={
                "reported_native_status": summary["status"],
                "source": "business-supervisor",
                "files": {
                    str(path.resolve()): digest(path)
                    for path in (summary_path, status_path, cleanup_path)
                },
            },
        )
    return native


def _deliver_candidates(
    deployment: Deployment,
    design_id: str,
    experiment: Path,
    objective: ObjectiveRef,
    *,
    campaign_id: str,
    output: Path | None = None,
    native_campaign: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deliver actual finished physical branches; the caller checks campaign state."""
    design = deployment.design(design_id)
    flow = experiment / "source/flow"
    state = experiment / "platform-state"
    output = output or experiment
    output.mkdir(exist_ok=True)
    jobs = Jobs(deployment, design_id, experiment)
    budget = measurement_budget(design)
    candidates = []
    rows = []
    outcomes = []
    runs = set()
    pending: WorkPending | None = None
    for path in sorted(state.glob("iteration-*/slot-*-route_finish.json")):
        outcome = {"receipt": str(path)}
        outcomes.append(outcome)
        try:
            native = read(path)
            status = text(native["status"], "$.flow.route.status")
            outcome["native_status"] = status
            if status != "succeeded":
                raise ValueError(f"Native Flow route ended with status {status}")
            run_id = identifier(native["run_id"], "$.flow.route.run_id")
            terminal = native["terminal_run"]
            if (
                native.get("campaign_id") != campaign_id
                or terminal.get("experiment_id") != campaign_id
                or terminal.get("run_id") != run_id
                or terminal.get("status") != "succeeded"
            ):
                raise ValueError(
                    f"Flow route receipt does not belong to campaign {campaign_id}"
                )
            slot = count(native["candidate_slot"], "$.flow.route.candidate_slot")
            if path.name != f"slot-{slot}-route_finish.json":
                raise ValueError("Flow route receipt belongs to another slot")
            candidate_id = text(native["candidate_id"], "$.flow.route.candidate_id")
            outcome.update(candidate_id=candidate_id, run_id=run_id)

            record = {"run": terminal, "artifacts": native["artifacts"]}
            folder = output / f"{path.parent.name}-{slot}"
            folder.mkdir(exist_ok=True)
            config = folder / "config.mk"
            recover_config(flow, state, native, config)
            archive = folder / "flow.zip"
            jobs.materialize(record, "flow_archive", archive)
            with zipfile.ZipFile(archive) as bundle:
                route = read_archive_json(bundle, "flow/logs/5_2_route.json")
            drc = count(route["detailedroute__route__drc_errors"], "$.route_drc")
            files = {}
            for suffix, kind in (
                ("odb", "raw_design_database"),
                ("spef", "raw_parasitics"),
            ):
                file = folder / ("6_final." + suffix)
                jobs.materialize(record, kind, file, suffix="/6_final." + suffix)
                files[suffix] = file
            key = folder.name + "-common"
            measurement = experiment / measurement_key(key, budget) / "measurement.json"
            measured = (
                read(measurement)
                if measurement.exists()
                else measure(
                    jobs,
                    key,
                    files["odb"],
                    files["spef"],
                    Path(design["sdc"]),
                    run_id,
                    objective.path,
                )
            )
            if measured["physical_run_id"] != run_id:
                raise ValueError("Saved measurement belongs to another physical run")
            measured.update(
                route_drc=drc,
                flow_archive=str(archive),
                candidate_id=candidate_id,
                native_config=str(config),
                native_flow_dir=str(flow),
                native_score="Retained in original Flow reports/CP0 feedback",
            )
            if (experiment / "recipe.json").is_file():
                measured["flow_recipe"] = str(experiment / "recipe.json")
            if native_campaign is not None:
                measured["native_campaign"] = native_campaign
                measured["native_method"] = {
                    "kind": "completed-physical-evidence-of-failed-flow-search",
                    "native_campaign": native_campaign,
                    "native_search_completed": False,
                }
            result_path = folder / "result.json"
            frame = publish(
                jobs, measured, result_path=result_path, modes=("orfs", "opensta")
            )
            row = candidate_row(result_path)
            if (row["design_id"], row["objective_id"], row["condition_id"]) != (
                design_id,
                objective.objective_id,
                objective.condition_id,
            ):
                raise ValueError(
                    "Flow candidate measurement differs from the campaign objective"
                )
            if row["run_id"] in runs:
                raise ValueError(
                    "Flow candidate duplicates a delivered measurement run"
                )
        except WorkPending as error:
            outcome.update(status="pending", pending=error.receipt)
            pending = pending or error
        except Exception as error:
            # Branch-local failures must leave completed sibling evidence available.
            outcome.update(
                status="rejected", error_type=type(error).__name__, detail=str(error)
            )
        else:
            candidates.append(frame)
            rows.append(row)
            runs.add(row["run_id"])
            outcome.update(status="delivered", result=row["result"])
    write(output / "branch-outcomes.json", outcomes)
    write(output / "candidates.json", candidates)
    if pending is not None:
        raise pending
    if not rows:
        raise RuntimeError(
            "No valid completed native Flow candidate; see branch-outcomes.json"
        )
    return write_candidate_delivery(
        output,
        rows,
        native_campaign=native_campaign,
        branch_outcomes=outcomes,
    )


def recover_config(
    flow: Path, state: Path, native: dict[str, Any], destination: Path
) -> None:
    """Later native rounds may replace config_N.mk; recover its frozen checkpoint."""
    name = "config_" + str(native["candidate_slot"]) + ".mk"
    wanted = native["input_hashes"]["config"]
    for path in flow.rglob(name):
        if digest(path) == wanted:
            shutil.copyfile(path, destination)
            return
    for path in (state / "checkpoints").glob("iteration-*/native-state.zip"):
        with zipfile.ZipFile(path) as bundle:
            for member in bundle.namelist():
                if (
                    Path(member).name == name
                    and archive_member_sha256(bundle, member) == wanted
                ):
                    extract_archive_member(bundle, member, destination)
                    return
    raise ValueError("Cannot recover the actual native candidate configuration")
