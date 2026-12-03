"""Verify frozen output proofs and independent replay evidence."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from eda_toolkits.objectives import file_sha256


def qualified_strategy(policy: dict[str, Any]) -> str:
    strategy = policy.get("equivalence_strategy", "sat")
    if strategy == "sat":
        raise ValueError(
            "Legacy EQY SAT failed the fixed-Liberty sequential negative control; "
            "configure equivalence_strategy=abc-pdr and its pinned solver manifest"
        )
    if strategy != "abc-pdr":
        raise ValueError("Unknown EQY strategy: " + str(strategy))
    return strategy


def proven_points(log: str) -> int:
    counts = re.findall(r"Of those cells (\d+) are proven and (\d+) are unproven", log)
    if (
        not counts
        or int(counts[-1][0]) == 0
        or int(counts[-1][1]) != 0
        or "Equivalence successfully proven!" not in log
    ):
        raise ValueError("No complete nonempty equivalence proof in the Yosys receipt")
    return int(counts[-1][0])


def verify_output_proof(
    proof: dict[str, Any],
    reference: Path,
    candidate: Path,
    netlists: set[str],
    libraries: list[dict[str, Any]],
) -> None:
    """Check the exact result pair, required physical inputs and proved outputs."""
    if not isinstance(proof, dict):
        raise ValueError("Missing output proof receipt")
    if (proof.get("reference_result"), proof.get("candidate_result")) != (
        str(reference),
        str(candidate),
    ):
        raise ValueError("Completed proof belongs to a different result pair")
    hashes = proof.get("input_hashes")
    required = netlists | {row["path"] for row in libraries}
    if not libraries or not isinstance(hashes, dict) or not required <= hashes.keys():
        raise ValueError("Completed proof lacks frozen netlist or Liberty inputs")
    if any(hashes[row["path"]] != row["sha256"] for row in libraries):
        raise ValueError("Completed proof used different declared Liberty models")
    for name, sha in hashes.items():
        if file_sha256(Path(name)) != sha:
            raise ValueError("Completed proof input changed: " + name)
    counts = tuple(
        proof.get(k) for k in ("proven_points", "unproven_points", "top_output_bits")
    )
    if any(type(n) is not int for n in counts) or not (
        counts[0] == counts[2] > 0 and counts[1] == 0
    ):
        raise ValueError("Completed proof does not cover all output obligations")
    if not isinstance(proof.get("run_id"), str) or not proof["run_id"].strip():
        raise ValueError("Missing output proof Run")
    # The original Yosys-only producer did not emit an engine field.
    engine = proof.get("engine", "yosys")
    if (
        engine == "yosys"
        and {"strategy", "proven_partitions", "solver", "partition_mode"} & proof.keys()
    ):
        raise ValueError(
            "EQY evidence requires its recorded engine and qualified strategy"
        )
    if engine == "eqy":
        qualified_strategy({"equivalence_strategy": proof.get("strategy", "sat")})
    elif engine != "yosys":
        raise ValueError("Unknown output proof engine")


def read_hashed_record(path: Path) -> tuple[dict[str, Any], str]:
    """Parse and fingerprint a single byte snapshot of an evidence document."""
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value, hashlib.sha256(raw).hexdigest()


def verify_replay_record(
    path: Path,
    measured: dict[str, Any],
    sha: str,
    receipt: dict[str, Any],
    metric_names: tuple[str, ...],
) -> None:
    """Bind the replay file, proof producer and SDK identities to one validation."""
    # These sidecars were emitted by validation even before replay_result_sha256.
    # They bind the saved replay to its original request and SDK-resolved Run.
    owner = path.parent.parent
    request = read_hashed_record(owner / "validation-request.json")[0]
    if any(
        receipt.get(k) != request.get(k)
        for k in ("reference", "result", "reference_sha256", "result_sha256")
    ):
        raise ValueError("Independent replay belongs to another validation request")
    if "proof_reuse" in receipt and "functional_requalification" in receipt:
        raise ValueError("Ambiguous output proof sources")
    if "proof_reuse" in receipt:
        if request.get("proof_reused") != receipt["proof_reuse"]:
            raise ValueError(
                "Detached proof differs from the frozen validation request"
            )
        bundle = _pinned_document(request["proof_reused"], request.get("proof_sha256"))
        proof = bundle.get("proof")
        if bundle.get("passed") is not True:
            raise ValueError("Detached output proof was not successful")
        sdk = read_hashed_record(owner / "replay-all-final-sdk-facts.json")[0]
        if (sdk.get("result"), sdk.get("result_sha256"), sdk.get("run_id")) != (
            str(path),
            sha,
            measured["run_id"],
        ):
            raise ValueError("Detached SDK evidence differs from the measured replay")
        checked = sdk.get("checked_12_raw_values")
        if (
            not isinstance(checked, dict)
            or not set(metric_names) <= checked.keys()
            or any(
                type(value) not in (int, float) or value != measured["metrics"].get(k)
                for k, value in checked.items()
            )
            or any(
                sdk.get(k) != measured.get(k)
                for k in ("condition_id", "objective_id", "route_drc")
            )
        ):
            raise ValueError("Detached SDK measurements differ from the replay")
        scopes = sdk.get("scope_identities")
    else:
        proof = (
            _requalified_proof(receipt, sha)
            if "functional_requalification" in receipt
            else read_hashed_record(owner / "logic/logical-equivalence.json")[0]
        )
        sdk = read_hashed_record(owner / "replay-sdk-query.json")[0]
        _verify_sdk_measurements(sdk.get("metrics"), measured, metric_names)
        scopes = sdk.get("scopes")
    if proof != receipt["logic"]:
        raise ValueError("Validation output proof differs from the saved proof receipt")
    snapshots = measured.get("snapshot_ids")
    if (
        not isinstance(snapshots, dict)
        or not snapshots.get("orfs")
        or not isinstance(scopes, dict)
    ):
        raise ValueError("Independent replay lacks a registered SDK measurement scope")
    for view, snapshot in snapshots.items():
        scope = scopes.get(view)
        if not isinstance(scope, dict) or (
            scope.get("snapshot_id"),
            scope.get("design_id"),
            scope.get("run_id"),
        ) != (snapshot, measured["design_id"], measured["run_id"]):
            raise ValueError(
                "Independent replay snapshot does not belong to the measured Run"
            )


def _verify_sdk_measurements(
    packet: Any, measured: dict[str, Any], metric_names: tuple[str, ...]
) -> None:
    """Check the SDK source values, including every occurrence of a common metric."""
    if not isinstance(packet, dict) or packet.get("status") != "available":
        raise ValueError("Missing independent replay SDK measurements")
    data = packet.get("data")
    snapshot = measured.get("snapshot_ids", {}).get("orfs")
    if not isinstance(data, dict) or not snapshot:
        raise ValueError("Missing independent replay SDK metric data or snapshot")
    identity = (measured["design_id"], measured["run_id"], snapshot)
    for scope in (packet.get("scope"), data.get("scope")):
        if (
            not isinstance(scope, dict)
            or (scope.get("design_id"), scope.get("run_id"), scope.get("snapshot_id"))
            != identity
        ):
            raise ValueError("Independent replay SDK metric scope differs")
    if (data.get("design_id"), data.get("run_id")) != identity[:2]:
        raise ValueError("Independent replay SDK metric Run differs")
    expected = measured["metrics"]
    seen = set()
    for group, field, status in (
        ("metrics", "raw_value", "available"),
        ("raw_metrics", "value", "parsed"),
    ):
        # SDK 0.2 initially exposed only the canonical table.
        rows = data.get(group, [] if group == "raw_metrics" else None)
        if not isinstance(rows, list):
            raise ValueError("Invalid independent replay SDK metric table")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid independent replay SDK metric row")
            key = row.get("raw_key")
            if key not in metric_names:
                continue
            value = row.get(field)
            if (
                row.get("status") != status
                or row.get("snapshot_id") != snapshot
                or type(value) not in (int, float)
                or value != expected.get(key)
            ):
                raise ValueError("Independent replay SDK measurement differs: " + key)
            seen.add(key)
    missing = set(metric_names) - seen
    if not missing:
        return
    # The earliest SDK 0.2 receipt omitted the raw table and its two area
    # rows. Its canonical rows identify the original measurement JSON by SHA.
    if (
        packet.get("contract_version") != "0.2"
        or {"raw_metrics", "raw_metric_count", "raw_metrics_page"} & data.keys()
        or not missing <= {"finish__design__core__area", "finish__design__die__area"}
    ):
        raise ValueError(
            "Missing independent replay SDK measurements: " + ", ".join(sorted(missing))
        )
    _verify_early_sdk_source(data["metrics"], measured, metric_names)


def _verify_early_sdk_source(
    rows: list[dict[str, Any]], measured: dict[str, Any], metric_names: tuple[str, ...]
) -> None:
    """Corroborate all seven values against the raw artifact cited by the old SDK."""
    metrics_file = measured.get("files", {}).get("metrics")
    if not isinstance(metrics_file, str):
        raise ValueError("Missing historical SDK measurement artifact")
    source, sha = read_hashed_record(Path(metrics_file))
    export = measured.get("exports", {}).get("orfs", {}).get("execution", {})
    producer = export.get("run", {}).get("run_id")
    if not producer or not any(
        isinstance(item, dict)
        and item.get("sha256") == sha
        and item.get("run_id") == producer
        and item.get("artifact_kind") == "raw_flow_metadata"
        and item.get("logical_path") == "inputs/metrics.json"
        for row in rows
        if row.get("raw_key") in metric_names
        for item in row.get("evidence", [])
    ):
        raise ValueError(
            "Historical SDK evidence does not identify the raw measurement artifact"
        )
    values = source.get("metrics")
    if not isinstance(values, dict) or any(
        type(values.get(k)) not in (int, float)
        or values[k] != measured["metrics"].get(k)
        for k in metric_names
    ):
        raise ValueError("Historical SDK measurement artifact differs from replay")


def _pinned_document(path: object, expected: object) -> dict[str, Any]:
    if not isinstance(path, str) or not isinstance(expected, str):
        raise ValueError("Pinned verification evidence requires a path and SHA256")
    value, sha = read_hashed_record(Path(path))
    if sha != expected:
        raise ValueError("Pinned verification evidence changed: " + path)
    return value


def _requalified_proof(receipt: dict[str, Any], replay_sha: str) -> dict[str, Any]:
    """Check the recorded replacement proof and the original physical validation."""
    association = receipt["functional_requalification"]
    qualification = _pinned_document(association["path"], association["sha256"])
    proof = _pinned_document(association["proof"], association["proof_sha256"])
    prior = _pinned_document(
        association["supersedes_logic_in"], association["prior_validation_sha256"]
    )
    source = qualification["source"]
    if (
        qualification.get("status") != "succeeded"
        or qualification.get("proof") != association["proof"]
        or qualification.get("proof_sha256") != association["proof_sha256"]
        or qualification.get("logical_run_id") != proof.get("run_id")
        or source.get("candidate_sha256") != receipt["result_sha256"]
        or source.get("reference_sha256") != receipt["reference_sha256"]
        or source.get("prior_validation_sha256")
        != association["prior_validation_sha256"]
        or association.get("physical_replay_reused") != receipt["replay_result"]
        or association.get("physical_replay_sha256") != replay_sha
        or any(
            prior.get(key) != receipt[key]
            for key in (
                "result_sha256",
                "reference_sha256",
                "replay_result",
                "independent_replay",
                "passed",
                "replay_exact",
                "sdk_identity_passed",
            )
        )
    ):
        raise ValueError(
            "Requalified proof does not bind this result pair and physical replay"
        )
    return proof
