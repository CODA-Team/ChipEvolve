import subprocess
import sys
import time

import pytest

from main_orch import (
    OpenROADCrash,
    is_better_eco_candidate,
    read_eco_constraints,
    wait_for_file_update,
    wait_for_sentinel,
)


@pytest.mark.parametrize(
    "regression",
    [
        {"drc": 1},
        {"hold_wns": -0.1},
        {"slew_violations": 1},
        {"cap_violations": 1},
        {"fanout_violations": 1},
        {"drv_total": 1},
    ],
)
def test_setup_gain_cannot_replace_clean_winner(regression):
    clean = {
        "wns": -20,
        "tns": -300,
        "hold_wns": 5,
        "hold_tns": 0,
        "slew_violations": 0,
        "cap_violations": 0,
        "fanout_violations": 0,
        "drv_total": 0,
        "drc": 0,
    }
    assert not is_better_eco_candidate({**clean, "wns": -19, **regression}, clean)


@pytest.mark.parametrize(
    "change, expected",
    [
        ({"wns": -19, "hold_wns": -3}, False),
        ({"wns": -19, "hold_wns": -1, "hold_tns": -51}, False),
        ({"wns": -19, "drc": 4}, False),
        ({"wns": -19, "drc": None}, True),
        ({"tns": -299}, True),
        ({"drc": 2}, True),
        ({"slew_violations": 0}, True),
        ({"tns": -301, "drc": 0}, False),
        ({}, False),
    ],
)
def test_winner_uses_available_constraints_and_setup_tie_breaks(change, expected):
    best = {
        "wns": -20,
        "tns": -300,
        "hold_wns": -2,
        "hold_tns": -50,
        "drc": 3,
        "slew_violations": 1,
    }
    assert is_better_eco_candidate({**best, **change}, best) is expected


def test_drv_total_compares_with_a_complete_breakdown():
    best = {
        "wns": -20,
        "slew_violations": 1,
        "cap_violations": 0,
        "fanout_violations": 0,
    }
    assert not is_better_eco_candidate({"wns": -19, "drv_total": 2}, best)


def test_drc_is_required_after_detailed_routing(tmp_path):
    report = tmp_path / "iter_qor.txt"
    report.write_text("hold_wns 0.25\nhold_tns 0\nslew_violations 2\n")
    assert read_eco_constraints(report)["hold_wns"] == 0.25
    with pytest.raises(
        RuntimeError, match="Detailed routing did not produce a DRC count"
    ):
        read_eco_constraints(report, routed=True)
    with report.open("a") as stream:
        stream.write("drc 0\n")
    assert read_eco_constraints(report, routed=True)["drc"] == 0


@pytest.mark.parametrize("wait_for", ["file", "sentinel"])
@pytest.mark.parametrize("exits", [False, True])
def test_openroad_wait_breaks_on_exit_or_timeout(
    monkeypatch, tmp_path, wait_for, exits
):
    monkeypatch.setattr("main_orch.OPENROAD_SESSION_LOG", tmp_path / "stdout.log")
    monkeypatch.setenv("TIMINGECO_OPENROAD_WAIT_TIMEOUT_S", "5" if exits else "0.1")
    # A partial line must not turn a readable pipe into a blocking readline().
    code = (
        "raise SystemExit(23)"
        if exits
        else "import time; print('openroad> puts DONE\\nworking', end='', flush=True); time.sleep(30)"
    )
    with subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE) as proc:
        try:
            start = time.monotonic()
            expected = OpenROADCrash if exits else TimeoutError
            with pytest.raises(expected, match="OpenROAD" if exits else "[Tt]imed out"):
                if wait_for == "file":
                    wait_for_file_update(proc, tmp_path / "missing-report", 0)
                else:
                    wait_for_sentinel(proc, "DONE")
            assert time.monotonic() - start < 2
            assert proc.poll() is not None
        finally:
            proc.kill()


def test_sentinel_can_span_reads(monkeypatch, tmp_path):
    log = tmp_path / "stdout.log"
    monkeypatch.setattr("main_orch.OPENROAD_SESSION_LOG", log)
    monkeypatch.setenv("TIMINGECO_OPENROAD_WAIT_TIMEOUT_S", "2")
    code = "import time; print('DO', end='', flush=True); time.sleep(0.1); print('NE', flush=True)"
    with subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE) as proc:
        wait_for_sentinel(proc, "DONE")
    assert log.read_text() == "DONE\n"
