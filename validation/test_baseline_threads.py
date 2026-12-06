import os
import shutil
import subprocess
from pathlib import Path

import pytest

DETAIL_PLACE = Path(__file__).resolve().parents[1] / "baseline/detail_place_evolve.tcl"


@pytest.mark.parametrize("cores", ["3", "0", None])
def test_evolved_placement_uses_positive_num_cores(tmp_path, cores):
    tclsh = shutil.which("tclsh")
    if tclsh is None:
        pytest.skip("tclsh is required for the placement driver check")
    (tmp_path / "load.tcl").write_text(
        """
namespace eval ord {
  proc get_db {} {return mock_db}
  proc get_db_block {} {return mock_block}
  proc get_db_tech {} {return mock_tech}
}
proc mock_db {args} {return NULL}
proc mock_block {args} {return {}}
proc mock_tech {args} {return 1000}
proc load_design {args} {}
proc source_step_tcl {args} {}
proc log_cmd {args} {puts $args}
"""
    )
    env = {
        **os.environ,
        **dict.fromkeys(
            ("SCRIPTS_DIR", "RESULTS_DIR", "REPORTS_DIR", "FLOW_HOME"), str(tmp_path)
        ),
    }
    env.pop("NUM_CORES", None)
    env["DPL_EVOLVE_DETAIL_ARGS"] = "-legalm_iterations 5"
    if cores is not None:
        env["NUM_CORES"] = cores
    driver = tmp_path / "driver.tcl"
    driver.write_text(
        "namespace eval utl { proc set_metrics_stage {args} {} }\n"
        f"source {{{DETAIL_PLACE}}}\n"
    )
    output = subprocess.check_output([tclsh, driver], env=env, text=True)
    placement_args = next(
        line.split()
        for line in output.splitlines()
        if line.startswith("detailed_placement_evolve ")
    )
    assert placement_args[3:] == ["-legalm_iterations", "5"] + (
        ["-threads", cores] if cores == "3" else []
    )
