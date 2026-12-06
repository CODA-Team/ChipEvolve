import shutil
import subprocess
from pathlib import Path

import pytest
from extract_metrics import extract_all_runs


FLOW = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("failed_slots", "returncode", "message"),
    [
        ("2", 0, "CP_0 TNS obtained for 2/3"),
        ("1", 1, "baseline is invalid"),
        ("123", 1, "0/3 evaluated runs produced a CP_0 TNS"),
    ],
)
def test_platform_cp0_evaluates_later_slots_after_failure(
    tmp_path, monkeypatch, failed_slots, returncode, message
):
    shutil.copyfile(FLOW / "eval_tns.sh", tmp_path / "eval_tns.sh")
    (tmp_path / "drp_config.json").write_text('{"power_budget": 0.0}')
    design = tmp_path / "designs/nangate45/gcd"
    design.mkdir(parents=True)
    (design / "cp0.txt").write_text("0.45\n")
    (design / "constraint.sdc").write_text("set clk_port_name clk\n")
    logs = tmp_path / "logs"
    logs.mkdir()
    for slot in range(1, 4):
        checkpoint = tmp_path / f"results/nangate45/gcd/run_{slot}/6_final.odb"
        checkpoint.parent.mkdir(parents=True)
        checkpoint.touch()
        (logs / f"nangate45_gcd_run{slot}.log").write_text(
            "Report metrics stage 6, finish\ntns -8\n"
            "[TNS_EVAL][final] tns_eval = -99\n[POWER_EVAL][final] power_eval = 99\n"
        )
        (logs / f"eval_tns_final_run{slot}.log").write_text(
            "tns -99\nTotal 0 0 0 99\n"
        )
    (tmp_path / "platform_leaf.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "slot = sys.argv[2]\n"
        "with Path('attempted').open('a') as attempts:\n"
        "    attempts.write(slot)\n"
        f"if slot in {failed_slots!r}:\n"
        "    sys.exit(17)\n"
        "Path(f'logs/eval_tns_final_run{slot}.log').write_text("
        "f'tns -{slot}\\nTotal 0 0 0 0.4\\n')\n"
    )
    monkeypatch.setenv("OPENROAD_EXE", "true")
    monkeypatch.setenv("DRP_EXECUTION_BACKEND", "platform")
    result = subprocess.run(
        ["bash", "eval_tns.sh", "nangate45", "gcd", "3", "1", "final"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )

    assert result.returncode == returncode, result.stdout + result.stderr
    assert message in result.stdout + result.stderr
    assert (tmp_path / "attempted").read_text() == "123"
    rows = extract_all_runs(
        logs, "nangate45", "gcd", 3, "final", 1, 1, require_cp0_tns=True
    )
    for slot, row in enumerate(rows, start=1):
        if str(slot) in failed_slots:
            assert f"run {slot} (final): CP_0 evaluation failed (exit 17)" in result.stderr
            assert row["tns"] == -8
            assert row["TNS_EVAL"] is None and row["power"] is None
        else:
            assert row["TNS_EVAL"] == slot and row["power"] == 0.4
    if returncode == 0:
        assert (design / "tns_base.txt").read_text() == "1.0000\n"
        assert (design / "power_base.txt").read_text() == "0.4\n"
    else:
        assert not (design / "tns_base.txt").exists()
        assert not (design / "power_base.txt").exists()
