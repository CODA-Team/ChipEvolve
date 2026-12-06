"""CP0 retains the baseline minimum-period meaning across report formats."""

import json
from pathlib import Path

import pytest
from extract_metrics import extract_all_runs, native_clock_unit, reference_ecp
from optimize import _extract_backup_metrics


FLOW = Path(__file__).resolve().parents[1]


def test_legacy_clock_period_remains_primary(tmp_path):
    log = tmp_path / "combined.log"
    log.write_text("Report metrics stage 6, finish\nclock period_min = 300.25\n")
    (tmp_path / "6_report.json").write_text(json.dumps({"finish__timing__fmax": 2e9}))
    assert reference_ecp(log, tmp_path) == 300.25


@pytest.mark.parametrize("unit,expected", [("ps", 500), ("ns", 0.5)])
def test_modern_fmax_preserves_native_clock_units(tmp_path, unit, expected):
    log = tmp_path / "combined.log"
    log.write_text("Running final_report.tcl\n")
    (tmp_path / "6_report.json").write_text(json.dumps({"finish__timing__fmax": 2e9}))
    assert reference_ecp(log, tmp_path, time_unit=unit) == expected


@pytest.mark.parametrize("fmax", [0, -1, float("nan"), None])
def test_missing_or_invalid_fmax_cannot_generate_cp0(tmp_path, fmax):
    log = tmp_path / "combined.log"
    log.write_text("no legacy timing report\n")
    (tmp_path / "6_report.json").write_text(json.dumps({"finish__timing__fmax": fmax}))
    assert reference_ecp(log, tmp_path) is None


def test_clock_units_match_all_configured_baselines():
    configurations = json.loads((FLOW / "drp_config.json").read_text())["configurations"]
    for config in configurations:
        assert native_clock_unit(config["platform"]) == config["clock_period_unit"]


@pytest.mark.parametrize(("platform", "period"), [("nangate45", 0.5), ("asap7", 500)])
def test_json_and_text_produce_identical_ecp_and_combo(tmp_path, platform, period):
    iteration = tmp_path / platform / "aes" / "result_dump_1"
    logs = iteration / "logs_dump"
    structured = logs / platform / "aes" / "run_1"
    structured.mkdir(parents=True)
    (logs / f"{platform}_aes_run1.log").write_text("Running final_report.tcl\n")
    (structured / "6_report.json").write_text(json.dumps({"finish__timing__fmax": 2e9}))
    (structured / "5_2_route.json").write_text(json.dumps(
        {"detailedroute__route__wirelength": 100}
    ))
    (logs / f"{platform}_aes_run2.log").write_text(
        "[INFO DRT-0198] Complete detail routing.\nTotal wire length = 100\n"
        f"Report metrics stage 6, finish\nclock period_min = {period}\n"
    )

    rows = extract_all_runs(logs, platform, "aes", 2, "final", 200, period)
    assert rows[0]["ecp"] == rows[1]["ecp"] == period
    assert rows[0]["combo"] == rows[1]["combo"] == 0.75
    assert _extract_backup_metrics(iteration, 1)["ecp"] == period
