"""Only the experiment owner may write its business status."""

import json

import pytest

from chip_evolve.core.config import business_lock, read, write
from chip_evolve.core.jobs import digest
from chip_evolve.core.lifecycle import pending
from chip_evolve.core.result_io import load_physical_result
from chip_evolve.workflow import cli, commands
from tests.test_business_contracts import context_file, result_file
from tests.test_local_business import deployment


def test_duplicate_continue_goal_preserves_the_existing_experiment(
    tmp_path, monkeypatch
):
    config = deployment(tmp_path)
    result = result_file(tmp_path, "previous")
    checkpoint = result.parent / "campaign/parents/selected/design_checkpoint.odb"
    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_bytes(b"qualified layout")
    frame = read(result)
    frame.update(
        snapshot_ids={"opendb": "snapshot-db", "orfs": "snapshot-metrics"},
        qualification={"input_odb_sha256": digest(checkpoint)},
    )
    write(result, frame)
    write(result.parent / "campaign/parent.json", {"source_hash": "selected"})
    write(result.parent / "evolve-config.json", {})
    context = context_file(tmp_path, load_physical_result(result))
    owned = config.experiment("gcd", "already-succeeded")
    status = owned / "status.json"
    write(status, {"status": "succeeded", "detail": "owned by the original run"})
    before = status.read_bytes()
    monkeypatch.setattr(
        "sys.argv",
        [
            "chip-evolve",
            "--config",
            str(config.path),
            "continue-goal",
            "--result",
            str(result),
            "--context",
            str(context),
            "--key",
            owned.name,
        ],
    )
    with business_lock(owned), pytest.raises(FileExistsError):
        cli.main()
    assert status.read_bytes() == before


def test_outer_cli_preserves_terminal_status_after_pending_transaction(
    tmp_path, monkeypatch, capsys
):
    d = deployment(tmp_path)
    experiment = d.experiment("gcd", "resumed")
    lifecycle = experiment / "jobs/common/lifecycle.json"
    with business_lock(experiment):
        pending_error = pending(
            lifecycle, reason="import_outcome_unknown", run_id="original-eda"
        )

    def recover_before_rendering(*args):
        with business_lock(experiment):
            write(experiment / "status.json", {"status": "succeeded"})
            write(lifecycle, {"status": "succeeded", "run_id": "original-eda"})
        raise pending_error

    monkeypatch.setattr(commands, "resume", recover_before_rendering)
    monkeypatch.setattr(
        "sys.argv",
        [
            "chip-evolve",
            "--config",
            str(d.path),
            "resume",
            "--design",
            "gcd",
            "--key",
            experiment.name,
        ],
    )
    assert cli.main() == 3
    assert json.loads(capsys.readouterr().out) == pending_error.receipt
    assert read(experiment / "status.json") == {"status": "succeeded"}
    assert read(lifecycle) == {"status": "succeeded", "run_id": "original-eda"}
