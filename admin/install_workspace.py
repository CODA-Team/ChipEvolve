"""Install the workspace into isolated environments from a wheel directory."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

PLATFORM_CLIENT = ["openroad-platform-contracts", "openroad-platform-client"]
TOOLKIT = [*PLATFORM_CLIENT, "eda-toolkits"]
EXECUTION_SERVICE_PACKAGES = [
    "openroad-platform-" + name
    for name in ("runtime", "registry", "evaluator", "provenance", "gateway")
]
WHEEL_SOURCE_DIRS = {
    "execution-foundation": (
        "contracts",
        "core/client",
        "core/runtime",
        "core/registry",
        "core/evaluator",
        "core/provenance",
        "gateway",
    ),
    "toolkits": (".",),
    "data-foundation": (".",),
    "data-interface": (".",),
    "agent/query-agent": (".",),
}
PACKAGES = {
    "execution-foundation": [*PLATFORM_CLIENT, *EXECUTION_SERVICE_PACKAGES],
    "data-foundation": [
        "openroad-app-data-foundation",
        *TOOLKIT,
        "openroad-platform-runtime",
    ],
    "data-interface": ["eda-ai-client"],
    "toolkits": [*TOOLKIT, "openroad-platform-runtime"],
    "agent/query-agent": ["agentic-eda-query-agent", "eda-ai-client", *TOOLKIT],
    "agent/flow-agent": TOOLKIT,
    "agent/dplevolve": [*TOOLKIT, "eda-ai-client"],
    "agent/goalevolve": [*TOOLKIT, "eda-ai-client"],
    "agent/timing-eco-agent": [*TOOLKIT, "eda-ai-client"],
    "admin": [*TOOLKIT, "eda-ai-client", *EXECUTION_SERVICE_PACKAGES],
}
CPU_TORCH = "torch"
CONSTRAINTS = Path(__file__).resolve().with_name("requirements-constraints.txt")
ENVIRONMENT_DEPENDENCIES = {
    "execution-foundation": ["mypy", "black"],
    "agent/query-agent": [
        "pydantic",
        "pyright[nodejs]",
        "import-linter",
    ],
    "agent/flow-agent": [
        "networkx",
        "numpy",
        "openai",
        "pandas",
        "pyyaml",
        "scikit-learn",
        "scipy",
        CPU_TORCH,
    ],
    "agent/dplevolve": ["pyyaml"],
    "agent/goalevolve": [
        "numpy",
        "pyyaml",
        "tree-sitter",
        "tree-sitter-cpp",
    ],
    "agent/timing-eco-agent": ["matplotlib", "numpy"],
}
BUILD_TOOLS = ("setuptools", "wheel")
TEST_TOOLS = ("pytest", "ruff")
EXTERNAL_DEPENDENCIES = (
    *BUILD_TOOLS,
    *TEST_TOOLS,
    *dict.fromkeys(
        requirement
        for requirements in ENVIRONMENT_DEPENDENCIES.values()
        for requirement in requirements
    ),
)


def git_at(directory: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=directory, text=True).strip()


def workspace_commits(workspace: Path) -> dict[str, str]:
    manifest = json.loads((workspace / "SOURCE_MANIFEST.json").read_text())
    pins = {row["path"]: row for row in manifest["modules"]}
    commits = {}
    for project in PACKAGES:
        directory = workspace / project
        if not directory.is_dir() or (
            project != "admin" and not (directory / ".git").exists()
        ):
            raise ValueError(f"Initialize the {project} checkout before installation")
        if project == "admin":
            commit = git_at(workspace, "rev-parse", "HEAD")
        else:
            expected = pins[project]
            commit, tree = git_at(
                directory, "show", "-s", "--format=%H%n%T", "HEAD"
            ).splitlines()
            gitlink = git_at(workspace, "rev-parse", f"HEAD:{project}")
            if commit != gitlink or commit != expected["source_commit"]:
                raise ValueError(
                    f"{project} must be at the workspace pin {expected['source_commit']}"
                )
            if tree != expected["source_tree"]:
                raise ValueError(
                    f"{project} source tree differs from SOURCE_MANIFEST.json"
                )
            if git_at(
                directory,
                "status",
                "--porcelain",
                "--untracked-files=normal",
                "--",
                ".",
            ):
                raise ValueError(f"{project} has local changes. Use a clean checkout.")
        venv = directory / ".venv"
        if venv.exists() or venv.is_symlink():
            raise ValueError(f"{project} already has a .venv. Use a fresh checkout.")
        commits[project] = commit
    return commits


def check_wheel_builds(builds: list[dict], commits: dict[str, str]) -> None:
    # Earlier bundles recorded the fully qualified build path.
    recorded = [
        (Path(row.get("source_path") or row["source"]), row["commit"]) for row in builds
    ]
    for project, directories in WHEEL_SOURCE_DIRS.items():
        for directory in directories:
            source = Path(project) / directory
            matches = [
                commit
                for path, commit in recorded
                if path.parts[-len(source.parts) :] == source.parts
            ]
            if matches != [commits[project]]:
                raise ValueError(
                    f"Wheels for {source} must be built from {commits[project]}"
                )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--packages", type=Path, required=True)
    p.add_argument("--dependencies", type=Path, required=True)
    p.add_argument("--evidence", type=Path, required=True)
    a = p.parse_args()
    a.workspace = a.workspace.resolve()
    a.evidence = a.evidence.resolve()
    manifest = json.loads((a.packages / "manifest.json").read_text())
    try:
        commits = workspace_commits(a.workspace)
        check_wheel_builds(manifest["builds"], commits)
    except ValueError as error:
        p.error(str(error))
    wheels = {}
    for name, expected in manifest["wheels"].items():
        path = (a.packages / name).resolve()
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Wheel digest differs: {name}")
        distribution = name.split("-", 1)[0].replace("_", "-").lower()
        if distribution in wheels:
            raise ValueError(f"Multiple candidate wheels for {distribution}")
        wheels[distribution] = str(path)
    missing = {
        name for packages in PACKAGES.values() for name in packages
    } - wheels.keys()
    if missing:
        p.error(f"Missing project wheels: {', '.join(sorted(missing))}")
    a.evidence.mkdir(parents=True, exist_ok=False)
    env = dict(
        os.environ,
        PYTHONNOUSERSITE="1",
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        NO_PROXY="localhost,127.0.0.1,::1",
        no_proxy="localhost,127.0.0.1,::1",
    )
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX"):
        env.pop(key, None)
    started = time.monotonic()
    records = []
    with ExitStack() as rollback, (a.evidence / "terminal.log").open("w") as terminal:
        for project, distributions in PACKAGES.items():
            directory = a.workspace / project
            venv = directory / ".venv"
            venv.mkdir()
            rollback.callback(shutil.rmtree, venv)
            subprocess.run(
                [sys.executable, "-m", "venv", str(venv)],
                env=env,
                check=True,
                stdout=terminal,
                stderr=subprocess.STDOUT,
            )
            python = venv / "bin/python"
            install = [
                str(python),
                "-m",
                "pip",
                "install",
                "--pre",
                "--no-index",
                "--constraint",
                str(CONSTRAINTS),
                "--find-links",
                str(a.dependencies.resolve()),
                *BUILD_TOOLS,
                *TEST_TOOLS,
                *(wheels[name] for name in distributions),
                *ENVIRONMENT_DEPENDENCIES.get(project, []),
            ]
            terminal.write(json.dumps(install) + "\n")
            terminal.flush()
            subprocess.run(
                install, env=env, check=True, stdout=terminal, stderr=subprocess.STDOUT
            )
            subprocess.run(
                [str(python), "-m", "pip", "check"],
                env=env,
                check=True,
                stdout=terminal,
                stderr=subprocess.STDOUT,
            )
            lock = subprocess.check_output(
                [str(python), "-m", "pip", "freeze", "--all"], env=env, text=True
            )
            evidence_name = directory.name
            (a.evidence / (evidence_name + "-environment.lock.txt")).write_text(lock)
            inspect = json.loads(
                subprocess.check_output(
                    [str(python), "-m", "pip", "inspect"], env=env, text=True
                )
            )
            if any(
                "dir_info" in row.get("direct_url", {}) for row in inspect["installed"]
            ):
                raise RuntimeError(
                    "A source checkout leaked into the installed environment"
                )
            (a.evidence / (evidence_name + "-pip-inspect.json")).write_text(
                json.dumps(inspect, indent=2) + "\n"
            )
            records.append(
                {
                    "project": project,
                    "commit": commits[project],
                    "python": str(python),
                    "installed_distributions": distributions,
                    "editable_dependencies": False,
                }
            )
        result = {
            "installed": records,
            "seconds": time.monotonic() - started,
            "wheel_hashes": manifest["wheels"],
            "runtime_source_dependencies": False,
            "validation": "Installation only; service/business replay is a separate acceptance.",
        }
        (a.evidence / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
        rollback.pop_all()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
