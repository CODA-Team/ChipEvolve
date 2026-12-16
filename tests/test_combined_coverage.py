"""Inspect the archive actually exposed by each extraction mode."""
import json
import sys
import zipfile

import pytest

from eda_toolkits.openroad import adapter

PHYSICAL = dict(source="opendb", instances="parsed", pins="parsed", nets="parsed",
                location="parsed", geometry="partial", routing="empty",
                pin_direction="parsed", macro_classification="parsed", driver_loads="parsed")


def extract(tmp_path, monkeypatch, physical=PHYSICAL, *, mode="openroad", report=None):
    folder = tmp_path / "query-data"
    folder.mkdir(exist_ok=True)
    inputs = dict(adapter=mode, snapshot_id="s", design_id="d", revision_id="r",
                  run_id="run", created_at="2026-10-08T00:00:00Z", stage="finish",
                  liberty_paths=["lib.lib"], sdc_path="s.sdc", openroad_bin="eda-openroad")
    request, result = tmp_path / "request", tmp_path / "result"
    request.write_text(json.dumps({"task": {"inputs": inputs}}))
    monkeypatch.setattr(sys, "argv", ["extract", "--request", str(request), "--result", str(result)])
    monkeypatch.setattr(adapter, "require_eda_memory", lambda: None)
    for name in ("opendb", "opensta"):
        monkeypatch.setattr(adapter, "prepare_" + name, lambda *_, name=name: dict(
            command=[name], output_directory="query-data"))

    def run(cmd, *args, **kwargs):
        if cmd == ["opendb"]:
            (folder / "coverage.json").write_text(json.dumps(physical))
        else:
            (folder / "timing_report.json").write_text(json.dumps(
                {"checks": []} if report is None else report))
        return 0

    monkeypatch.setattr(adapter, "run_logged", run)
    if adapter.main():
        assert not (tmp_path / "query-data.zip").exists()
        return json.loads(result.read_text())["failure"]["message"]
    with zipfile.ZipFile(tmp_path / "query-data.zip") as bundle:
        return json.loads(bundle.read("coverage.json"))


@pytest.mark.parametrize("report,status", [
    ({"checks": []}, "empty"), ({}, "unsupported"),
    ({"checks": [{"path_type": "max", "source_path": [{"pin": "U/Q"}]}]}, "parsed"),
])
def test_combined_keeps_declared_coverage(tmp_path, monkeypatch, report, status):
    data = extract(tmp_path, monkeypatch, dict(PHYSICAL, timing="parsed"), report=report)
    assert {key: data[key] for key in PHYSICAL} == dict(PHYSICAL, source="openroad")
    assert data["timing"] == status


@pytest.mark.parametrize("bad", [None, {}, dict(PHYSICAL, source="other"), dict(PHYSICAL, pins=True)])
def test_no_combined_archive_for_invalid_coverage(tmp_path, monkeypatch, bad):
    assert "OpenDB coverage" in extract(tmp_path, monkeypatch, bad)


def test_stale_physical_coverage_is_never_inherited(tmp_path, monkeypatch):
    folder = tmp_path / "query-data"
    folder.mkdir()
    (folder / "coverage.json").write_text(json.dumps(PHYSICAL))
    assert "fresh coverage" in extract(tmp_path, monkeypatch)
    assert extract(tmp_path, monkeypatch, mode="opensta") == dict(
        source="opensta", timing="empty", dbnetwork="unsupported")
