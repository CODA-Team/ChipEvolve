"""Runtime commands and timestamps shared by local workflows."""

from __future__ import annotations

from datetime import UTC, datetime
from shutil import which

from chip_evolve.core.config import Deployment
from chip_evolve.core.contracts import BusinessInputError


def now() -> str:
    return datetime.now(UTC).isoformat()


def require_codex() -> str:
    executable = which("codex")
    if executable is None:
        raise BusinessInputError(
            "missing_executable",
            "$.codex",
            "Install the Codex CLI on PATH and run codex login.",
        )
    return executable


def container(deployment: Deployment, command: list[str]) -> list[str]:
    runtime = deployment.value["runtime"]
    result = [runtime["executable"], "exec", "--cleanenv", "--no-home"]
    for path in runtime["bind_roots"]:
        result += ["--bind", path + ":" + path]
    return [*result, runtime["image"], *command]
