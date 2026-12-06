import subprocess
from types import SimpleNamespace

import pytest

import main_orch


@pytest.mark.parametrize("mode", ["baseline", "paired", "missing", "empty", "unpaired", "reroute"])
def test_openroad_loads_parasitics_for_the_selected_odb(monkeypatch, tmp_path, mode):
    baseline_odb = tmp_path / "6_final.odb"
    baseline_spef = tmp_path / "6_final.spef"
    snapshot_odb = tmp_path / "best routed.odb"
    snapshot_spef = tmp_path / "best routed.spef"
    baseline_spef.write_text("baseline parasitics")
    if mode == "paired":
        snapshot_spef.write_text("snapshot parasitics")
    elif mode == "empty":
        snapshot_spef.touch()

    def capture_env(*args, env, **kwargs):
        return env

    monkeypatch.setattr(main_orch, "DESIGN_DIR", tmp_path)
    monkeypatch.setattr(main_orch, "DESIGN_TOP", "6_final")
    monkeypatch.setattr(main_orch, "ASAP7_PDK", str(tmp_path))
    monkeypatch.setenv("BACKTRACE_SPEF", str(baseline_spef))
    monkeypatch.setattr(main_orch, "subprocess", SimpleNamespace(
        Popen=capture_env, PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT,
    ))
    if mode == "baseline":
        env = main_orch.start_openroad()
    else:
        spef_path = snapshot_spef if mode in {"paired", "missing", "empty"} else None
        env = main_orch.start_openroad(snapshot_odb, spef_path, reroute=mode == "reroute")

    driver = tmp_path / "load.tcl"
    driver.write_text(r"""
rename source real_source
proc source {path} {}
proc read_db {path} {puts "OBS db $path"}
proc read_lef {path} {}
proc read_liberty {path} {}
proc define_process_corner {args} {}
proc read_sdc {path} {}
proc extract_parasitics {flag model} {puts "OBS extract $model"}
proc write_spef {path} {
    set fp [open $path w]
    puts $fp "extracted parasitics"
    close $fp
    puts "OBS write $path"
}
proc read_spef {path} {puts "OBS read $path"}
""" + f"\nreal_source {{{main_orch.OpenROAD_design_tcl}}}\n")
    result = subprocess.run(["tclsh", str(driver)], capture_output=True, text=True, env=env, check=True)
    operations = [line[4:] for line in result.stdout.splitlines() if line.startswith("OBS ")]

    if mode == "baseline":
        assert operations == [f"db {baseline_odb}", f"read {baseline_spef}"]
    elif mode == "paired":
        assert operations == [f"db {snapshot_odb}", f"read {snapshot_spef}"]
    elif mode == "reroute":
        assert operations == [f"db {snapshot_odb}"]
    else:
        db, extract, write, read = operations
        assert db == f"db {snapshot_odb}"
        assert extract == f"extract {tmp_path / 'rcx_patterns.rules'}"
        assert write.startswith("write ")
        assert read == f"read {write.removeprefix('write ')}"
        assert read != f"read {baseline_spef}"
