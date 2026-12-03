"""Public package contracts load cleanly without eager workflow imports."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_package_exports_public_contracts_without_eager_workflow_imports():
    program = (
        "import json, sys, chip_evolve; "
        "from chip_evolve.core import contracts; "
        "exports = {name: getattr(chip_evolve, name) is getattr(contracts, name) "
        "for name in chip_evolve.__all__}; "
        "eager = [m for m in ('chip_evolve.workflow', 'chip_evolve.execution', "
        "'chip_evolve.facts') if m in sys.modules]; "
        "print(json.dumps({'count': len(chip_evolve.__all__), "
        "'all_match': all(exports.values()), 'eager': eager}))"
    )
    result = subprocess.run(
        [sys.executable, "-E", "-s", "-c", program],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    import json

    payload = json.loads(result.stdout)
    assert payload["count"] == 11
    assert payload["all_match"] is True
    assert payload["eager"] == []


@pytest.mark.parametrize("module", ["comparisons", "continuation"])
def test_workflow_module_runners_preserve_help_without_warnings(module):
    result = subprocess.run(
        [
            sys.executable,
            "-E",
            "-s",
            "-m",
            "chip_evolve.workflow." + module,
            "--help",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "--help" in result.stdout


def test_workspace_owner_is_independent_of_caller_cwd(tmp_path):
    from chip_evolve.core.config import workspace_root
    from chip_evolve.core.jobs import ROOT as jobs_root

    previous = Path.cwd()
    try:
        os.chdir(tmp_path)
        assert jobs_root == workspace_root() == ROOT
        assert (jobs_root / "chip-evolve.py").is_file()
    finally:
        os.chdir(previous)
