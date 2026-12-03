"""Native context writers must not need lazy Tcl timezone initialization."""

from pathlib import Path

import pytest
from test_native_instance_identity import tcl

REPORTS = r"""
rename get_cells base_get_cells
proc get_cells {args} {
    if {[lindex $args end] eq "ordinary"} {return sta_driver}
    return [base_get_cells {*}$args]
}
proc report_checks {args} {
    set f [open [lindex $args end] w]
    if {[lindex $args [expr {[lsearch $args -format]+1}]] eq "full"} {
        puts $f {0.0 0.0 ^ ordinary/Q (BUF_X1)}
    } else {
        puts $f {endpoint 0.0 0.0 -0.125 (VIOLATED)}
    }
    close $f
}
"""
COMMANDS = (
    ("eco_rank_fanout_by_slack ordinary", "", "load_a/A -0.125"),
    ("eco_dump_path_siblings", "1", "endpoint -0.125"),
    ("eco_dump_fanout_ranks", "2", "load_a/A -0.125"),
)


@pytest.mark.parametrize(("command", "args", "row"), COMMANDS)
def test_report_body_survives_unavailable_timezone_formatting(
    tmp_path: Path, command: str, args: str, row: str
):
    original, limited = tmp_path / "normal.rpt", tmp_path / "limited.rpt"
    result = tcl(
        REPORTS
        + f"\n{command} {{{original}}} {args}\n"
        + r"""
rename clock native_clock
proc clock {subcommand args} {
    if {$subcommand in {seconds microseconds}} {
        return [native_clock $subcommand {*}$args]
    }
    error {timezone formatting unavailable in embedded Tcl}
}
"""
        + f"\nset code [catch {{{command} {{{limited}}} {args}}} message]\n"
        + "puts [list REPORT_STATUS $code $message]\n"
    )
    assert "REPORT_STATUS 0" in result
    first, second = original.read_text(), limited.read_text()
    assert "epoch " in second.splitlines()[0]
    assert row.split() in [line.split() for line in first.splitlines()]
    assert row.split() in [line.split() for line in second.splitlines()]
    # Only the comment timestamp may change; retain the original context body.
    assert first.splitlines()[1:] == second.splitlines()[1:]


@pytest.mark.parametrize(("command", "args", "row"), COMMANDS)
def test_writer_still_reports_actual_output_failure(
    tmp_path: Path, command: str, args: str, row: str
):
    missing = tmp_path / "missing-directory/report.rpt"
    result = tcl(
        REPORTS
        + f"\nset code [catch {{{command} {{{missing}}} {args}}} message]\n"
        + "puts [list REPORT_STATUS $code $message]\n"
    )
    assert "REPORT_STATUS 1" in result
    assert "couldn't open" in result
    assert not missing.exists()


def test_timing_reports_use_configured_temp_directory(tmp_path, monkeypatch):
    scratch = tmp_path / "tcl scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))
    siblings, fanout = tmp_path / "siblings.rpt", tmp_path / "fanout.rpt"
    result = tcl(
        REPORTS
        + r"""
rename report_checks mock_report_checks
proc report_checks {args} {
    set path [lindex $args end]
    if {[file dirname $path] ne $::env(TMPDIR)} {
        error "report path is outside TMPDIR: $path"
    }
    mock_report_checks {*}$args
}
puts [list PATHS [eco_top_paths_through inst ordinary]]
puts [list FANOUT [eco_rank_fanout_by_slack ordinary]]
"""
        + f"eco_dump_path_siblings {{{siblings}}}\n"
        + f"eco_dump_fanout_ranks {{{fanout}}} 2\n"
    )
    assert "PATHS {{endpoint -0.125}}" in result
    assert "FANOUT {{load_a/A -0.125} {load_b/A -0.125}}" in result
    assert ["endpoint", "-0.125"] in [
        line.split() for line in siblings.read_text().splitlines()
    ]
    assert ["load_a/A", "-0.125"] in [
        line.split() for line in fanout.read_text().splitlines()
    ]
    assert list(scratch.iterdir()) == []


def test_fanout_propagates_report_error_and_removes_temporary_file(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    result = tcl(
        REPORTS
        + r"""
proc report_checks {args} {error {timing report unavailable}}
set code [catch {eco_rank_fanout_by_slack ordinary} detail]
puts [list RANK_STATUS $code $detail]
"""
    )
    assert "RANK_STATUS 1 {timing report unavailable}" in result
    assert list(tmp_path.iterdir()) == []
