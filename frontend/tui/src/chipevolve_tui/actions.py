"""Local write and diagnosis operations, independent of the read-only BFF client."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import signal
import sys
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .embedded_bff import _find_bff

CAPABILITIES = ("orfs", "flow", "dpl", "goal", "eco")
READ_ONLY = "Read-only mode: launch with --config local.json to enable live Agent dialog and controls"
CommandExecutor = Callable[[list[str]], Awaitable[tuple[int, str, str]]]


class ActionUnavailableError(RuntimeError):
    """The current connection has no local action runner."""


@dataclass(frozen=True, slots=True)
class ActionOutcome:
    ok: bool
    exit_code: int
    command_preview: str
    summary: str
    detail: str = ""
    pending_receipt: dict[str, Any] | None = None
    citations: tuple[str, ...] = ()


def _segment(value: str) -> str:
    if (
        not value
        or value in {".", ".."}
        or any(char in "/\\" or ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError("Use a single design, experiment, or run identifier.")
    return value


def _option(name: str, value: str) -> list[str]:
    return [f"{name}={value}"] if value.startswith("-") else [name, value]


def _object(output: str) -> dict[str, Any]:
    # WorkPending prints its JSON receipt on the final line.
    for line in (output.strip(), *reversed(output.splitlines())):
        if line.lstrip().startswith("{"):
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value
    return {}


async def _subprocess(command: list[str]) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        start_new_session=os.name == "posix",
    )
    try:
        stdout, stderr = await process.communicate()
    except asyncio.CancelledError:
        with suppress(ProcessLookupError):
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        await process.communicate()
        raise
    return (
        process.returncode,
        stdout.decode(errors="replace"),
        stderr.decode(errors="replace"),
    )


class LocalActionRunner:
    def __init__(
        self,
        config_path: Path | None,
        *,
        repo_root: Path | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        command_executor: CommandExecutor | None = None,
    ) -> None:
        self.enabled = config_path is not None
        self._executor = command_executor or _subprocess
        self._transport = transport
        if config_path is not None:
            config_path = config_path.resolve()
            config = json.loads(config_path.read_text(encoding="utf-8"))
            self._state_root = Path(config["state_root"]).resolve()
            self._kernel_url = config["kernel_url"].rstrip("/")
            root = (
                repo_root.resolve() if repo_root is not None else _find_bff().parents[2]
            )
            python = root / "admin/.venv/bin/python"
            self._base = [
                str(python) if python.is_file() else sys.executable,
                str(root / "chip-evolve.py"),
                "--config",
                str(config_path),
            ]

    def require_enabled(self) -> None:
        if not self.enabled:
            raise ActionUnavailableError(READ_ONLY)

    def _experiment(self, design_id: str, key: str) -> Path:
        self.require_enabled()
        folder = self._state_root / "experiments" / _segment(design_id) / _segment(key)
        if folder.resolve() != folder:
            raise ValueError(
                "Experiment paths must stay inside the deployment state without symlinks."
            )
        return folder

    def result_path(self, design_id: str, key: str) -> Path:
        path = self._experiment(design_id, key) / "result.json"
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"No registered result for {design_id}/{key}.")
        return path

    def build_diagnose_command(
        self, result_path: Path, question: str, *, against_path: Path | None = None
    ) -> list[str]:
        self.require_enabled()
        command = [*self._base, "diagnose", "--result", str(result_path)]
        if against_path is not None:
            command.extend(["--against", str(against_path)])
        return [*command, *_option("--question", question)]

    async def ask_agent(
        self,
        design_id: str,
        experiment_key: str,
        question: str,
        *,
        reference_key: str | None = None,
    ) -> ActionOutcome:
        result = self.result_path(design_id, experiment_key)
        reference = (
            self.result_path(design_id, reference_key) if reference_key else None
        )
        command = self.build_diagnose_command(result, question, against_path=reference)
        return await self._run(command, "Diagnosis", context_root=result.parent)

    async def resume_experiment(
        self, design_id: str, experiment_key: str
    ) -> ActionOutcome:
        self._experiment(design_id, experiment_key)
        command = [
            *self._base,
            "resume",
            *_option("--design", design_id),
            *_option("--key", experiment_key),
        ]
        return await self._run(command, "Resume")

    def build_dispatch_command(
        self,
        design_id: str,
        capability: str,
        key: str,
        *,
        source_result: Path | None = None,
        strategy: Sequence[str] = (),
        rounds: int | None = None,
        candidates: int | None = None,
    ) -> list[str]:
        self._experiment(design_id, key)
        if capability not in CAPABILITIES:
            raise ValueError(f"Choose a capability from {', '.join(CAPABILITIES)}.")
        command = [
            *self._base,
            "run",
            *_option("--design", design_id),
            "--capability",
            capability,
            *_option("--key", key),
        ]
        if source_result is not None:
            command.extend(_option("--source", str(source_result)))
            if capability == "orfs":
                command.extend(["--operation", "replay"])
        for override in strategy:
            name, separator, value = override.partition("=")
            if not separator or not name.strip() or not value.strip():
                raise ValueError("Strategy overrides must use key=value.")
            command.extend(_option("--strategy", override))
        for flag, value in (("--rounds", rounds), ("--candidates", candidates)):
            if value is not None:
                command.extend([flag, str(value)])
        return command

    async def dispatch_run(
        self,
        design_id: str,
        capability: str,
        key: str,
        *,
        source_result: Path | None = None,
        strategy: Sequence[str] = (),
        rounds: int | None = None,
        candidates: int | None = None,
    ) -> ActionOutcome:
        command = self.build_dispatch_command(
            design_id,
            capability,
            key,
            source_result=source_result,
            strategy=strategy,
            rounds=rounds,
            candidates=candidates,
        )
        return await self._run(command, "Dispatch")

    async def _run(
        self, command: list[str], label: str, *, context_root: Path | None = None
    ) -> ActionOutcome:
        preview = shlex.join(command)
        try:
            code, stdout, stderr = await self._executor(command)
        except OSError as error:
            return ActionOutcome(
                False, 1, preview, f"{label} could not start", str(error)
            )
        payload = _object(stdout)
        detail = "\n".join(part.strip() for part in (stdout, stderr) if part.strip())
        if code == 3:
            reason = (
                payload.get("reason")
                or payload.get("waiting_for")
                or "Work is still pending"
            )
            return ActionOutcome(
                False, code, preview, f"WorkPending · {reason}", detail, payload or None
            )
        if code != 0:
            state = "input or validation error" if code == 2 else "failed"
            return ActionOutcome(False, code, preview, f"{label} {state}", detail)
        citations = tuple(str(item) for item in payload.get("citations", ()))
        if context_root is not None and isinstance(payload.get("context"), str):
            citations = citations or self._context_citations(
                context_root, Path(payload["context"])
            )
        summary = (
            payload.get("summary") or payload.get("answer") or f"{label} completed"
        )
        if not isinstance(summary, str):
            summary = f"{label} completed"
        return ActionOutcome(True, code, preview, summary, detail, citations=citations)

    @staticmethod
    def _context_citations(root: Path, context: Path) -> tuple[str, ...]:
        # The real diagnose receipt points to the professional context containing evidence.
        try:
            path = context.resolve()
            if (
                not path.is_relative_to(root)
                or path.name != "professional-context.json"
            ):
                return ()
            evidence = _object(path.read_text(encoding="utf-8")).get("evidence", [])
        except OSError:
            return ()
        return tuple(
            dict.fromkeys(
                item["locator"]["uri"]
                for item in evidence
                if isinstance(item.get("locator", {}).get("uri"), str)
            )
        )

    async def cancel_run(self, run_id: str) -> ActionOutcome:
        return await self._run_control(run_id, "cancel", {})

    async def retry_run(
        self, run_id: str, *, reason: str = "TUI retry"
    ) -> ActionOutcome:
        return await self._run_control(run_id, "retry", {"reason": reason})

    async def _run_control(
        self, run_id: str, action: str, body: dict[str, str]
    ) -> ActionOutcome:
        self.require_enabled()
        identifier = quote(_segment(run_id), safe="")
        url = f"{self._kernel_url}/kernel/runs/{identifier}/{action}"
        preview = f"POST {url}"
        try:
            async with httpx.AsyncClient(
                trust_env=False, transport=self._transport
            ) as http:
                response = await http.post(url, json=body)
        except httpx.RequestError as error:
            return ActionOutcome(
                False,
                1,
                preview,
                f"Execution Foundation request failed · {type(error).__name__}",
            )
        run = _object(response.text).get("run", {})
        state = f" · {run['status']}" if run.get("status") else ""
        summary = (
            f"{action.title()} accepted for {run_id}{state}"
            if response.is_success
            else f"{action.title()} failed · HTTP {response.status_code}"
        )
        return ActionOutcome(
            response.is_success,
            0 if response.is_success else 1,
            preview,
            summary,
            response.text,
        )
