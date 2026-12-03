import json
import subprocess
import sys
from pathlib import Path

import pytest

from admin import install_workspace as installer


@pytest.mark.parametrize("use_relative_path", [False, True])
def test_wheel_build_commit_must_match_the_checkout(monkeypatch, use_relative_path):
    monkeypatch.setattr(
        installer, "WHEEL_SOURCE_DIRS", {"execution-foundation": ("core/runtime",)}
    )
    build = {
        "source": "/other/checkout/execution-foundation/core/runtime",
        "commit": "built-version",
    }
    if use_relative_path:
        build["source_path"] = "execution-foundation/core/runtime"
    installer.check_wheel_builds([build], {"execution-foundation": "built-version"})
    with pytest.raises(
        ValueError, match="execution-foundation/core/runtime.*target-version"
    ):
        installer.check_wheel_builds(
            [build], {"execution-foundation": "target-version"}
        )


def test_failed_install_cleans_only_its_own_environments(tmp_path, monkeypatch):
    projects = {"first": [], "second": []}
    workspace = tmp_path / "checkout"
    for project in projects:
        (workspace / project).mkdir(parents=True)
    existing = workspace / "other/.venv"
    existing.mkdir(parents=True)
    evidence = tmp_path / "evidence"
    packages = tmp_path / "packages"
    packages.mkdir()
    (packages / "manifest.json").write_text(json.dumps({"builds": [], "wheels": {}}))
    monkeypatch.setattr(installer, "PACKAGES", projects)
    monkeypatch.setattr(installer, "WHEEL_SOURCE_DIRS", {})
    monkeypatch.setattr(
        installer, "workspace_commits", lambda _: dict.fromkeys(projects, "pin")
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "install_workspace.py",
            "--workspace",
            str(workspace),
            "--packages",
            str(packages),
            "--evidence",
            str(evidence),
            "--dependencies",
            str(tmp_path),
        ],
    )

    def run(command, **_):
        if command[1:3] == ["-m", "venv"]:
            assert Path(command[3]).is_dir()
        if (
            command[1:4] == ["-m", "pip", "install"]
            and Path(command[0]).parent.parent == workspace / "second/.venv"
        ):
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(
        subprocess, "check_output", lambda *_, **__: '{"installed": []}'
    )
    with pytest.raises(subprocess.CalledProcessError):
        installer.main()
    assert all(not (workspace / project / ".venv").exists() for project in projects)
    assert existing.is_dir()
    assert (evidence / "first-environment.lock.txt").is_file()
    assert "--no-index" in (evidence / "terminal.log").read_text()
    assert not (evidence / "summary.json").exists()
