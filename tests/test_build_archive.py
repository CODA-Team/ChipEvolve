"""The offline importer only publishes verified complete new archives."""

import hashlib
import json
from contextlib import closing

import pytest
from openroad_platform_contracts import ContractError
from openroad_app_data_foundation.build_archive import build_archive
from openroad_app_data_foundation.repository import DataStore


def export(root, key):
    p = root / key
    p.mkdir()
    (p / "manifest.json").write_text(
        json.dumps(
            dict(
                snapshot_id=key,
                design_id="design",
                revision_id="r",
                run_id="trial",
                stage=key,
                created_at="2026-10-09",
            )
        )
    )
    (p / "objects.jsonl").write_text(
        json.dumps(
            dict(
                object_id="i",
                kind="instance",
                name="top/u",
                attributes=dict(master="BUF"),
            )
        )
        + "\n"
    )
    return p


def test_seal_new_file_and_preserve_existing(tmp_path):
    path = tmp_path / "team report.sqlite"
    inputs = [export(tmp_path, k) for k in ("place", "route")]
    receipt = build_archive(inputs, path, tmp_path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == receipt["sha256"]
    assert set(receipt["snapshots"]) == {"place", "route"}
    with closing(DataStore(path, read_only=True)) as store:
        assert (
            store.entities_named("place", "instance", "top/u")[0]["attributes"][
                "master"
            ]
            == "BUF"
        )
    with pytest.raises(FileExistsError):
        build_archive(inputs, path, tmp_path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == receipt["sha256"]


def test_failed_import_does_not_publish(tmp_path):
    path = tmp_path / "archive.db"
    item = export(tmp_path, "place")
    with pytest.raises(ContractError):
        build_archive([item, item], path, tmp_path)
    assert not path.exists()
    (tmp_path / "archive.db-wal").write_bytes(b"old")
    with pytest.raises(FileExistsError):
        build_archive([item], path, tmp_path)
    assert not path.exists()
    assert (tmp_path / "archive.db-wal").read_bytes() == b"old"


def test_corrupt_destination_copy_is_never_published(tmp_path, monkeypatch):
    from openroad_app_data_foundation import build_archive as archive

    sha = archive._sha256

    def damage(pending):
        with pending.open("r+b") as stream:
            stream.seek(-1, 2)
            last = stream.read(1)[0]
            stream.seek(-1, 2)
            stream.write(bytes([last ^ 1]))
        return sha(pending)

    monkeypatch.setattr(archive, "_sha256", damage)
    path = tmp_path / "archive.db"
    with pytest.raises(ValueError, match="digest mismatch"):
        build_archive([export(tmp_path, "place")], path, tmp_path)
    assert not path.exists()
