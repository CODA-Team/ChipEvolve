"""Checkpoint archives keep large members out of memory and publish atomically."""

import hashlib
import shutil
import zipfile

import pytest

from chip_evolve.core.artifact_inputs import (
    extract_archive_member,
    flatten_archive,
    placement_archive,
    verify_stage_archive,
)
from chip_evolve.core.jobs import digest


def test_checkpoint_streams_members_and_hashes_with_zip64(tmp_path, monkeypatch):
    original = tmp_path / "original.zip"
    flat, placed = tmp_path / "flat.zip", tmp_path / "placed.zip"
    odb, sdc = tmp_path / "new.odb", tmp_path / "new.sdc"
    large = b"placement" * (256 * 1024)
    odb.write_bytes(large)
    sdc.write_text("clock")
    with zipfile.ZipFile(original, "w") as bundle:
        bundle.write(odb, "flow/results/platform/design/base/2_floorplan.odb")
        bundle.write(odb, "flow/objects/platform/design/base/route.spef")

    def reject_read(*args, **kwargs):
        pytest.fail("Checkpoint code loaded a whole ZIP member")

    monkeypatch.setattr(zipfile.ZipFile, "read", reject_read)
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 1024 * 1024)
    flatten_archive(original, flat)
    placement_archive(flat, odb, placed, sdc)
    with zipfile.ZipFile(placed, "a") as bundle:
        bundle.writestr("flow/combined.log", "OpenROAD read_db /work/3_place.odb\n")
    expected = hashlib.sha256(large).hexdigest()
    assert verify_stage_archive(placed, expected, "cts") == [
        "OpenROAD read_db /work/3_place.odb"
    ]
    with zipfile.ZipFile(placed) as bundle:
        for name in ("flow/results/2_floorplan.odb", "flow/objects/route.spef"):
            assert bundle.getinfo(name).extract_version >= 45
            target = tmp_path / name.rsplit("/", 1)[-1]
            extract_archive_member(bundle, name, target)
            assert digest(target) == expected


@pytest.mark.parametrize("writer", ["flatten", "placement"])
@pytest.mark.parametrize("existing", [False, True])
def test_failed_zip_copy_cleans_temp_and_preserves_destination(
    tmp_path, monkeypatch, writer, existing
):
    original, destination = tmp_path / "in.zip", tmp_path / "out.zip"
    with zipfile.ZipFile(original, "w") as bundle:
        bundle.writestr("flow/results/2_floorplan.odb", b"input")
    if existing:
        destination.write_bytes(b"previous output")
    before = set(tmp_path.iterdir())

    def fail_mid_copy(src, dst, *, length):
        assert length == 1024 * 1024
        if existing:
            assert destination.read_bytes() == b"previous output"
        else:
            assert not destination.exists()
        dst.write(src.read(2))
        raise OSError("write interrupted")

    monkeypatch.setattr(shutil, "copyfileobj", fail_mid_copy)
    with pytest.raises(OSError, match="write interrupted"):
        if writer == "flatten":
            flatten_archive(original, destination)
        else:
            placement_archive(
                original, tmp_path / "new.odb", destination, tmp_path / "new.sdc"
            )
    assert set(tmp_path.iterdir()) == before
    if existing:
        assert destination.read_bytes() == b"previous output"
