"""A successful flag cannot replace the inputs or a distinct measured replay."""

from pathlib import Path

import pytest
from eda_toolkits.objectives import condition_id, objective_id

from chip_evolve.core.config import read, write
from chip_evolve.core import selection
from chip_evolve.core.jobs import digest
from tests.test_adoption_consistency import frame_at, validation_for
from tests.test_local_business import deployment

POWER = "finish__power__total"


@pytest.fixture
def pair(tmp_path):
    config = deployment(tmp_path)
    reference = frame_at(tmp_path, "reference")
    candidate = frame_at(tmp_path, "candidate", 0.9)
    lib = tmp_path / "timing.lib"
    lib.write_text("library(sample) {}")
    goal_path = tmp_path / "objective.json"
    goal = read(goal_path)
    goal["conditions"]["libraries"] = [{"path": str(lib), "sha256": digest(lib)}]
    goal["objective_id"] = objective_id(goal)
    write(goal_path, goal)
    for path in (reference, candidate):
        value = read(path)
        value.update(objective_id=goal["objective_id"], condition_id=condition_id(goal))
        if path == candidate:
            netlist = candidate.parent / "candidate.v"
            netlist.write_text("module candidate(); endmodule")
            value["files"]["v"] = str(netlist)
        write(path, value)
    return config, reference, candidate, validation_for(candidate, reference), lib


@pytest.mark.parametrize("missing", ["all", "reference", "candidate", "liberty"])
def test_proof_requires_both_netlists_and_the_frozen_library(pair, missing):
    config, reference, candidate, validation, lib = pair
    data = read(validation)
    hashes = data["logic"]["input_hashes"]
    assert len(hashes) == 3
    if missing == "all":
        hashes.clear()
    else:
        paths = {
            "reference": read(reference)["files"]["v"],
            "candidate": read(candidate)["files"]["v"],
            "liberty": str(lib),
        }
        del hashes[paths[missing]]
    write(validation, data)
    before = digest(validation)
    with pytest.raises(ValueError, match="lacks frozen"):
        selection.select(config, candidate, "must reject", validation=validation)
    assert digest(validation) == before
    assert not (config.state / "designs/gcd").exists()


@pytest.mark.parametrize(
    "change",
    [
        "claimed_run",
        "same_actual_run",
        "reference_run",
        "sdk_run",
        "replay_power",
        "claimed_power",
        "replay_drc",
        "raw_sha",
        "request",
        "proof_producer",
        "frozen_unit",
        "native_power_unit",
    ],
)
def test_replay_identity_and_actual_measurements_control_adoption(pair, change):
    config, reference, candidate, validation, _ = pair
    data = read(validation)
    comparison = data["independent_replay"]
    replay_path = Path(data["replay_result"])
    measured = read(replay_path)
    sdk_path = validation.parent / "replay-sdk-query.json"
    if change == "claimed_run":
        comparison["candidate_run_id"] = read(candidate)["run_id"]
    elif change == "same_actual_run":
        measured["run_id"] = comparison["candidate_run_id"] = read(candidate)["run_id"]
    elif change == "reference_run":
        run = read(reference)["run_id"]
        measured["run_id"] = comparison["candidate_run_id"] = run
        sdk = read(sdk_path)
        sdk["scopes"]["orfs"]["run_id"] = run
        sdk["metrics"]["scope"]["run_id"] = run
        sdk["metrics"]["data"]["scope"]["run_id"] = run
        sdk["metrics"]["data"]["run_id"] = run
        write(sdk_path, sdk)
    elif change == "sdk_run":
        sdk = read(sdk_path)
        sdk["scopes"]["orfs"]["run_id"] = "unrelated"
        write(sdk_path, sdk)
    elif change == "replay_power":
        measured["metrics"][POWER] = 1.5
    elif change == "claimed_power":
        comparison["deltas"][POWER].update(reference=1.5, candidate=1.5)
    elif change == "replay_drc":
        measured["route_drc"] = 3
    elif change == "raw_sha":
        data["replay_result_sha256"] = "0" * 64
    elif change == "request":
        req = validation.parent / "validation-request.json"
        write(req, {**read(req), "result_sha256": "1" * 64})
    elif change == "proof_producer":
        data["logic"]["run_id"] = "unrelated"
    else:
        # Even an old goal with no explicit unit cannot explain two conflicting reports.
        value = read(candidate)
        value["conditions"] = {"units": {"power": "W"}}
        write(candidate, value)
        data["result_sha256"] = digest(candidate)
        request_path = validation.parent / "validation-request.json"
        write(request_path, dict(read(request_path), result_sha256=digest(candidate)))
        if change == "native_power_unit":
            measured["metrics"]["run__flow__platform__power_units"] = "1mW"
        else:
            measured["conditions"] = {"units": {"power": "mW"}}
    write(validation, data)
    write(replay_path, measured)
    before = (digest(candidate), digest(replay_path), digest(validation))
    with pytest.raises(ValueError):
        selection.select(config, candidate, "must reject", validation=validation)
    assert (digest(candidate), digest(replay_path), digest(validation)) == before
    assert not (config.state / "designs/gcd").exists()


def test_earliest_yosys_receipt_verified_offline_and_bytes_preserved(pair):
    config, _, candidate, validation, _ = pair
    receipt = read(validation)
    assert "replay_result_sha256" not in receipt
    del receipt["logic"]["engine"]
    write(validation.parent / "logic/logical-equivalence.json", receipt["logic"])
    write(validation, receipt)
    original = validation.read_bytes()
    decision = selection.select(config, candidate, "qualified", validation=validation)
    assert decision["adopted"]
    assert decision["replay_result_sha256"] == digest(Path(receipt["replay_result"]))
    assert validation.read_bytes() == original


@pytest.mark.parametrize(
    "change",
    [
        "missing_packet",
        "missing_metric",
        "wrong_metric_scope",
        "wrong_row_snapshot",
        "boolean_zero",
        "changed_raw_area",
        "contradictory_duplicate",
    ],
)
def test_sdk_measurements_required_for_adoption(pair, change):
    config, _, candidate, validation, _ = pair
    sdk_path = validation.parent / "replay-sdk-query.json"
    sdk = read(sdk_path)
    data = sdk["metrics"]["data"]
    if change == "missing_packet":
        del sdk["metrics"]
    elif change == "missing_metric":
        data["raw_metrics"].pop()
    elif change == "wrong_metric_scope":
        sdk["metrics"]["scope"]["run_id"] = "other"
    elif change == "wrong_row_snapshot":
        data["metrics"][0]["snapshot_id"] = "other"
    elif change == "boolean_zero":
        row = next(r for r in data["metrics"] if r["raw_value"] == 0)
        row["raw_value"] = False
    elif change == "changed_raw_area":
        data["raw_metrics"][0]["value"] += 1
    else:
        row = next(r for r in data["metrics"] if r["raw_key"] == POWER)
        data["raw_metrics"].append(
            dict(row, status="parsed", value=row["raw_value"] + 1)
        )
    write(sdk_path, sdk)
    with pytest.raises(ValueError, match="SDK"):
        selection.select(config, candidate, "unconfirmed", validation=validation)
    assert not (config.state / "designs/gcd").exists()


@pytest.mark.parametrize(
    "change", ["valid", "artifact_bytes", "producer", "area_value"]
)
def test_early_sdk_requires_original_raw_artifact_for_missing_area_rows(pair, change):
    config, _, candidate, validation, _ = pair
    sdk_path = validation.parent / "replay-sdk-query.json"
    sdk = read(sdk_path)
    data = sdk["metrics"]["data"]
    del data["raw_metrics"]
    replay = Path(read(validation)["replay_result"])
    measured = read(replay)
    raw = replay.parent / "common/metrics.json"
    source = dict(measured["metrics"])
    if change == "area_value":
        source["finish__design__core__area"] += 1
    write(raw, {"metrics": source})
    measured["files"]["metrics"] = str(raw)
    measured["exports"] = {"orfs": {"execution": {"run": {"run_id": "export"}}}}
    write(replay, measured)
    data["metrics"][0]["evidence"] = [
        {
            "artifact_kind": "raw_flow_metadata",
            "logical_path": "inputs/metrics.json",
            "run_id": "wrong" if change == "producer" else "export",
            "sha256": digest(raw),
        }
    ]
    if change == "artifact_bytes":
        raw.write_bytes(raw.read_bytes() + b"\n")
    write(sdk_path, sdk)
    if change == "valid":
        assert selection.select(config, candidate, "verified", validation=validation)[
            "adopted"
        ]
    else:
        with pytest.raises(ValueError, match="SDK"):
            selection.select(config, candidate, "unconfirmed", validation=validation)
        assert not (config.state / "designs/gcd").exists()


def test_changed_replay_between_verification_and_publication_preserves_incumbent(
    pair, monkeypatch
):
    config, _, candidate, validation, _ = pair
    selected = selection.select(config, candidate, "qualified", validation=validation)
    root = config.state / "designs/gcd"
    pointer = (root / "incumbent.json").read_bytes()
    verify = selection.checked_validation

    def changed(*args):
        receipt = verify(*args)
        replay = Path(receipt["replay_result"])
        replay.write_bytes(replay.read_bytes() + b"\n")
        return receipt

    monkeypatch.setattr(selection, "checked_validation", changed)
    with pytest.raises(ValueError, match="changed during adoption"):
        selection.select(config, candidate, "replayed", validation=validation)
    assert (root / "incumbent.json").read_bytes() == pointer
    assert list((root / "decisions").glob("*.json")) == [Path(selected["decision"])]


@pytest.mark.parametrize("indicator", [{"strategy": "sat"}, {"proven_partitions": 4}])
def test_engine_less_eqy_cannot_enter_yosys_compatibility_path(pair, indicator):
    config, _, candidate, validation, _ = pair
    data = read(validation)
    del data["logic"]["engine"]
    data["logic"].update(indicator)
    write(validation.parent / "logic/logical-equivalence.json", data["logic"])
    write(validation, data)
    with pytest.raises(ValueError, match="EQY"):
        selection.select(config, candidate, "must reject", validation=validation)
    assert not (config.state / "designs/gcd").exists()


@pytest.mark.parametrize("corrupt", [False, True])
def test_explicit_detached_proof_and_sdk_receipt_bind_exact_artifacts(pair, corrupt):
    config, _, candidate, validation, _ = pair
    receipt = read(validation)
    owner = validation.parent
    detached = owner / "other-proof/final-functional-proof.json"
    proof = receipt["logic"]
    write(detached, {"proof": proof, "passed": True})
    request = read(owner / "validation-request.json")
    request.update(proof_reused=str(detached), proof_sha256=digest(detached))
    write(owner / "validation-request.json", request)
    receipt["proof_reuse"] = str(detached)
    write(validation, receipt)
    replay = Path(receipt["replay_result"])
    actual = read(replay)
    write(
        owner / "replay-all-final-sdk-facts.json",
        {
            "result": str(replay),
            "run_id": actual["run_id"],
            "result_sha256": digest(replay),
            "scope_identities": read(owner / "replay-sdk-query.json")["scopes"],
            "checked_12_raw_values": actual["metrics"],
            "condition_id": actual["condition_id"],
            "objective_id": actual["objective_id"],
            "route_drc": actual["route_drc"],
        },
    )
    (owner / "replay-sdk-query.json").unlink()
    (owner / "logic/logical-equivalence.json").unlink()
    if corrupt:
        detached.write_bytes(detached.read_bytes() + b"\n")
        with pytest.raises(ValueError, match="Pinned verification evidence changed"):
            selection.select(config, candidate, "must reject", validation=validation)
        assert not (config.state / "designs/gcd").exists()
    else:
        assert selection.select(
            config, candidate, "detached proof", validation=validation
        )["adopted"]


@pytest.mark.parametrize("corrupt", [False, True])
def test_requalified_proof_can_reuse_unchanged_prior_physical_measurement(
    pair, corrupt
):
    config, _, candidate, prior, _ = pair
    original = read(prior)
    proof_path = prior.parent.parent / "new-proof/logical-equivalence.json"
    proof = dict(
        original["logic"], run_id="new-output-proof", engine="eqy", strategy="abc-pdr"
    )
    write(proof_path, proof)
    q_path = proof_path.parent / "requalification.json"
    write(
        q_path,
        {
            "status": "succeeded",
            "proof": str(proof_path),
            "proof_sha256": digest(proof_path),
            "logical_run_id": proof["run_id"],
            "source": {
                "candidate_sha256": original["result_sha256"],
                "reference_sha256": original["reference_sha256"],
                "prior_validation_sha256": digest(prior),
            },
        },
    )
    association = {
        "path": str(q_path),
        "sha256": digest(q_path),
        "proof": str(proof_path),
        "proof_sha256": digest(proof_path),
        "supersedes_logic_in": str(prior),
        "prior_validation_sha256": digest(prior),
        "physical_replay_reused": original["replay_result"],
        "physical_replay_sha256": digest(Path(original["replay_result"])),
    }
    replacement = proof_path.parent / "validation.json"
    if corrupt:
        association["physical_replay_sha256"] = "0" * 64
    write(
        replacement, dict(original, logic=proof, functional_requalification=association)
    )
    if corrupt:
        with pytest.raises(ValueError, match="Requalified proof"):
            selection.select(config, candidate, "must reject", validation=replacement)
        assert not (config.state / "designs/gcd").exists()
    else:
        assert selection.select(
            config, candidate, "qualified proof", validation=replacement
        )["adopted"]


@pytest.mark.parametrize("goal_has_units", [False, True])
def test_adoption_preserves_pointer_and_decisions_if_incumbent_conditions_conflict(
    tmp_path, goal_has_units
):
    config = deployment(tmp_path)
    reference = frame_at(tmp_path, "reference")
    incumbent = frame_at(tmp_path, "incumbent")
    candidate = frame_at(tmp_path, "candidate", 0.9)
    if goal_has_units:
        goal_path = tmp_path / "objective.json"
        goal = read(goal_path)
        goal["conditions"]["units"] = {"power": "W"}
        goal["objective_id"] = objective_id(goal)
        write(goal_path, goal)
        for path in (reference, incumbent, candidate):
            frame = read(path)
            frame.update(
                condition_id=condition_id(goal), objective_id=goal["objective_id"]
            )
            write(path, frame)

    decision = selection.select(
        config,
        incumbent,
        "original incumbent",
        validation=validation_for(incumbent, reference),
    )
    root = config.state / "designs/gcd"
    # Reproduce a frozen, previously adopted receipt, including its original hash.
    old = read(incumbent)
    old["conditions"] = {"units": {"power": "mW"}}
    write(incumbent, old)
    pointers = [
        root / "incumbent.json",
        root / "scopes" / decision["scope_id"] / "incumbent.json",
    ]
    for pointer in pointers:
        record = read(pointer)
        record["result_sha256"] = digest(incumbent)
        write(pointer, record)
    if not goal_has_units:
        frame = read(candidate)
        frame["conditions"] = {"units": {"power": "W"}}
        write(candidate, frame)
    before = [p.read_bytes() for p in pointers]
    decisions = sorted((root / "decisions").glob("*.json"))
    with pytest.raises(ValueError, match="conflicting measurement conditions"):
        selection.select(
            config,
            candidate,
            "lower power",
            validation=validation_for(candidate, reference),
        )
    assert [p.read_bytes() for p in pointers] == before
    assert sorted((root / "decisions").glob("*.json")) == decisions
