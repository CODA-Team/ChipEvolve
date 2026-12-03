"""Persist Codex adoption decisions with existing goal and fact boundaries."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from eda_toolkits.objectives import (
    condition_id,
    load_objective,
    require_same_conditions,
    verify_conditions,
)

from chip_evolve.core.config import Deployment, adoption_lock, read, write
from chip_evolve.core.contracts import (
    SingleResult,
    measurement_observations,
    require_same_observations,
    verify_observed_conditions,
)
from chip_evolve.core.jobs import digest
from chip_evolve.core.metrics import LOWER_BOUNDS, METRICS, UPPER_BOUNDS, metric_issues
from chip_evolve.core.proof_policy import (
    read_hashed_record,
    verify_output_proof,
    verify_replay_record,
)


def violations(frame: dict[str, Any]) -> list[str]:
    invalid = metric_issues(frame)
    if invalid:
        return invalid
    return _measured_violations(frame, read(frame["objective"])["constraints"])


def _measured_violations(frame: dict[str, Any], limits: dict[str, Any]) -> list[str]:
    metrics = frame["metrics"]
    return bound_violations(
        metrics,
        limits,
        frame["route_drc"],
        metrics.get("finish__timing__drv__max_fanout"),
    )


def result_violations(result: SingleResult) -> list[str]:
    """Evaluate validated values with the same bound table as legacy receipts."""
    m, c = result.metrics, result.objective.constraints
    metrics: dict[str, float] = dict(zip(METRICS, m.quantities(), strict=True))
    metrics.update(
        {
            "finish__timing__drv__max_slew": m.max_slew,
            "finish__timing__drv__max_cap": m.max_cap,
            "design__violations": m.placement,
        }
    )
    limits = {
        "setup_tns_ns_min": c.setup_tns_min,
        "hold_tns_ns_min": c.hold_tns_min,
        "max_slew_violations": c.max_slew,
        "max_cap_violations": c.max_cap,
        "placement_violations": c.placement,
        "route_drc": c.route_drc,
        "power_total_w_max": c.power_w,
        "cell_area_um2_max": c.cell_area,
        "core_area_um2_max": c.core_area,
        "die_area_um2_max": c.die_area,
    }
    return bound_violations(metrics, limits, result.route_drc, m.fanout)


def bound_violations(
    metrics: dict[str, float],
    limits: dict[str, float],
    drc: int,
    fanout: float | None,
) -> list[str]:
    failed = [
        limit
        for limit, metric in UPPER_BOUNDS.items()
        if metrics[metric] > limits[limit]
    ]
    failed += [
        limit
        for limit, metric in LOWER_BOUNDS.items()
        if metrics[metric] < limits[limit]
    ]
    if drc > limits["route_drc"]:
        failed.append("route_drc")
    if fanout is not None and fanout > 0:
        failed.append("max_fanout_violations")
    return failed


def select_result(
    deployment: Deployment, result: SingleResult, reason: str, *, validation: Path
) -> dict[str, Any]:
    """Typed adoption boundary; legacy publication retains its proof/lock policy."""
    if digest(result.origin.path) != result.origin.sha256:
        raise ValueError("Candidate changed after loading")
    return select(deployment, result.origin.path, reason, validation=validation)


def _check_conditions(
    frame: dict[str, Any], goal: dict[str, Any], identity: str
) -> None:
    if (
        frame.get("design_id"),
        frame.get("objective_id"),
        frame.get("condition_id"),
    ) != (goal["design_id"], goal["objective_id"], identity):
        raise ValueError(
            "Validation and candidate have different business goals or conditions"
        )
    verify_observed_conditions(
        measurement_observations(frame),
        goal["conditions"],
        objective_id=goal["objective_id"],
        condition_id=identity,
    )


def _checked_replay(
    reference: dict[str, Any],
    candidate: dict[str, Any],
    receipt: dict[str, Any],
    goal: dict[str, Any],
    identity: str,
) -> str:
    comparison = receipt.get("independent_replay")
    if not isinstance(comparison, dict) or not isinstance(
        comparison.get("deltas"), dict
    ):
        raise ValueError("Missing independent replay comparison or metric deltas")
    if not isinstance(receipt.get("replay_result"), str):
        raise ValueError("Missing independent replay result")
    replay_path = Path(receipt["replay_result"])
    measured, sha = read_hashed_record(replay_path)
    if "replay_result_sha256" in receipt and receipt["replay_result_sha256"] != sha:
        raise ValueError("Independent replay result changed after validation")
    _check_conditions(measured, goal, identity)
    run = measured.get("run_id")
    if (
        not isinstance(run, str)
        or not run
        or run in (candidate["run_id"], reference["run_id"])
        or comparison.get("candidate_run_id") != run
        or comparison.get("reference_run_id") != candidate["run_id"]
        or comparison.get("objective_id") != goal["objective_id"]
        or comparison.get("condition_id") != identity
    ):
        raise ValueError("Independent replay measurement Run or conditions differ")

    for frame in (reference, candidate):
        require_same_observations(
            measurement_observations(frame), measurement_observations(measured)
        )
    verify_replay_record(replay_path, measured, sha, receipt, METRICS)

    _check_replay_metrics(candidate, measured, comparison, goal)
    return sha


def _check_replay_metrics(
    candidate: dict[str, Any],
    measured: dict[str, Any],
    comparison: dict[str, Any],
    goal: dict[str, Any],
) -> None:
    if metric_issues(measured) or _measured_violations(measured, goal["constraints"]):
        raise ValueError("Independent replay requires valid and feasible measurements")
    invalid = metric_issues(candidate)
    # The historical raw select API records a rejection for invalid candidates.
    # Only candidates with valid metrics can proceed to a PPA comparison.
    if comparison.get("constraint_violations") != []:
        raise ValueError("Adoption requires exact feasible replay")
    for key in METRICS:
        row = comparison.get("deltas", {}).get(key, {})
        if (
            not isinstance(row, dict)
            or type(row.get("delta")) not in (int, float)
            or row["delta"] != 0
        ):
            raise ValueError("Adoption requires exact feasible replay: " + key)
        actual = measured["metrics"][key]
        if row.get("candidate", actual) != actual or (
            not invalid
            and (
                candidate["metrics"][key] != actual
                or row.get("reference", actual) != actual
            )
        ):
            raise ValueError(
                "Independent replay metrics differ from recorded comparison: " + key
            )


def checked_validation(result_path: Path, validation: Path) -> dict[str, Any]:
    """Verify a result and its evidence for public comparison/adoption callers."""
    candidate, sha = read_hashed_record(result_path)
    invalid = metric_issues(candidate)
    if invalid:
        raise ValueError("Invalid candidate metrics: " + ", ".join(invalid))
    return _validation_evidence(candidate, sha, validation)


def _validation_evidence(
    candidate: dict[str, Any], result_sha: str, validation: Path
) -> dict[str, Any]:
    receipt, validation_sha = read_hashed_record(validation)
    if receipt["result_sha256"] != result_sha:
        raise ValueError("Validation belongs to a different or changed result")
    reference_path = Path(receipt["reference"])
    reference, reference_sha = read_hashed_record(reference_path)
    if receipt["reference_sha256"] != reference_sha:
        raise ValueError("Validated reference changed")
    require_same_conditions(reference, candidate)
    goal = load_objective(candidate["objective"])
    verify_conditions(goal)
    identity = condition_id(goal)
    for frame in (reference, candidate):
        _check_conditions(frame, goal, identity)
    require_same_observations(
        measurement_observations(reference), measurement_observations(candidate)
    )
    if not all(
        receipt.get(key) is True
        for key in ("passed", "replay_exact", "sdk_identity_passed")
    ):
        raise ValueError("Adoption requires complete proof and exact feasible replay")
    verify_output_proof(
        receipt.get("logic", {}),
        reference_path,
        Path(receipt["result"]),
        {reference["files"]["v"], candidate["files"]["v"]},
        goal["conditions"]["libraries"],
    )
    replay_sha = _checked_replay(reference, candidate, receipt, goal, identity)
    return {
        "validation": str(validation.resolve()),
        "validation_sha256": validation_sha,
        "result_sha256": result_sha,
        "replay_result": receipt["replay_result"],
        "replay_result_sha256": replay_sha,
        "reference_run_id": reference["run_id"],
        "design_revision_sha256": receipt["logic"]["input_hashes"][
            reference["files"]["v"]
        ],
        "objective_id": candidate["objective_id"],
        "condition_id": identity,
    }


def select(
    deployment: Deployment, result_path: Path, reason: str, *, validation: Path
) -> dict[str, Any]:
    candidate, result_sha = read_hashed_record(result_path)
    if metric_issues(candidate):
        # The raw compatibility API persists a rejection for malformed metrics.
        verified = _validation_evidence(candidate, result_sha, validation)
    else:
        verified = checked_validation(result_path, validation)
    if result_sha != verified["result_sha256"]:
        raise ValueError("Candidate changed during adoption")
    scope = {
        key: verified[key]
        for key in ("design_revision_sha256", "objective_id", "condition_id")
    }
    scope_id = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    directory = deployment.state / "designs" / candidate["design_id"]
    with adoption_lock(directory):
        if (
            digest(result_path) != result_sha
            or digest(validation) != verified["validation_sha256"]
            or digest(Path(verified["replay_result"]))
            != verified["replay_result_sha256"]
        ):
            raise ValueError("Candidate, validation or replay changed during adoption")
        return _select(directory, result_path, candidate, reason, verified, scope_id)


def _select(
    directory: Path,
    result_path: Path,
    candidate: dict[str, Any],
    reason: str,
    verified: dict[str, Any],
    scope_id: str,
) -> dict[str, Any]:
    frozen = load_objective(candidate["objective"])
    _check_conditions(candidate, frozen, verified["condition_id"])
    failed = metric_issues(candidate) or _measured_violations(
        candidate, frozen["constraints"]
    )
    pointer = directory / "scopes" / scope_id / "incumbent.json"
    if pointer.exists():
        saved = read(pointer)
        incumbent_path = saved["result"]
        incumbent, incumbent_sha = read_hashed_record(Path(incumbent_path))
        if incumbent_sha != saved["result_sha256"]:
            raise ValueError("Retained result changed after adoption")
        require_same_conditions(incumbent, candidate)
        _check_conditions(incumbent, frozen, verified["condition_id"])
        require_same_observations(
            measurement_observations(incumbent), measurement_observations(candidate)
        )
        # Codex chooses the tradeoff; this only prevents replacing an incumbent
        # with a result that is strictly worse on every requested PPA quantity.
        quantities = [
            "finish__timing__setup__tns",
            "finish__power__total",
            "finish__design__instance__area",
        ]
        old, new = incumbent["metrics"], candidate["metrics"]
        if (
            not metric_issues(candidate)
            and not metric_issues(incumbent)
            and new[quantities[0]] <= old[quantities[0]]
            and all(new[k] >= old[k] for k in quantities[1:])
            and any(new[k] != old[k] for k in quantities)
        ):
            failed.append("dominated_incumbent")
    receipt = {
        "design_id": candidate["design_id"],
        "candidate": str(result_path),
        "codex_reason": reason,
        "adopted": not failed,
        "failed_conditions": failed,
        "incumbent": read(pointer)["result"] if pointer.exists() else None,
        "scope_id": scope_id,
        **verified,
    }
    if not failed:
        retained = {
            "result": str(result_path),
            "run_id": candidate["run_id"],
            "objective_id": candidate["objective_id"],
            "reason": reason,
            "scope_id": scope_id,
            **verified,
        }
        write(pointer, retained)
        # A convenience projection of the selected scope, not a cross-goal winner.
        write(directory / "incumbent.json", retained)
        receipt["incumbent"] = str(result_path)
    decision = directory / "decisions" / (uuid4().hex + ".json")
    receipt["decision"] = str(decision)
    write(decision, receipt)
    return receipt
