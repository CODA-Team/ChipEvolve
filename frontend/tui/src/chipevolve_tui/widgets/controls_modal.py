"""Local run controls, recovery and dispatch in a single modal."""

from __future__ import annotations

import shlex
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Select, Static

from ..actions import (
    CAPABILITIES,
    READ_ONLY,
    ActionOutcome,
    ActionUnavailableError,
    LocalActionRunner,
)
from ..views.experiment_detail import ExperimentSelection
from .agent_console import ActionFinished


class ControlsModal(ModalScreen[None]):
    BINDINGS = [Binding("escape", "dismiss", "Close", priority=True)]

    def __init__(
        self,
        actions: LocalActionRunner,
        *,
        run_id: str | None,
        design: str | None,
        experiment: ExperimentSelection | None,
    ) -> None:
        super().__init__()
        self.actions, self.run_id, self.experiment = actions, run_id, experiment
        self.design = experiment.design if experiment else design or ""
        self._confirmation: tuple[str, str] | None = None
        self._busy = False

    def compose(self) -> ComposeResult:
        enabled = self.actions.enabled
        with VerticalScroll(id="control-dialog", classes="modal-panel"):
            yield Static(
                Text("LOCAL ACTIVE" if enabled else READ_ONLY),
                id="control-mode",
                classes="notice",
            )
            yield Static("Run Control", classes="section-title")
            with Horizontal(classes="filters"):
                yield Input(
                    self.run_id or "",
                    placeholder="Run ID",
                    id="control-run-id",
                    disabled=not enabled,
                )
                yield Button("Cancel Run", id="control-cancel", disabled=not enabled)
                yield Button("Retry Run", id="control-retry", disabled=not enabled)
            confirmation = Static("", id="control-confirmation", classes="notice")
            confirmation.display = False
            yield confirmation
            yield Static("Experiment Resume", classes="section-title")
            with Horizontal(classes="filters"):
                yield Input(
                    self.design,
                    placeholder="Design ID",
                    id="control-resume-design",
                    disabled=not enabled,
                )
                yield Input(
                    self.experiment.key if self.experiment else "",
                    placeholder="Experiment key",
                    id="control-resume-key",
                    disabled=not enabled,
                )
                yield Button(
                    "Resume Pending Experiment",
                    id="control-resume",
                    disabled=not enabled,
                )
            yield Static("Quick Dispatch", classes="section-title")
            with Horizontal(classes="filters"):
                yield Input(
                    self.design,
                    placeholder="Design ID",
                    id="dispatch-design",
                    disabled=not enabled,
                )
                yield Select(
                    [(cap, cap) for cap in CAPABILITIES],
                    value="orfs",
                    allow_blank=False,
                    id="dispatch-capability",
                    disabled=not enabled,
                )
                yield Input(
                    placeholder="New experiment key",
                    id="dispatch-key",
                    disabled=not enabled,
                )
            with Horizontal(classes="filters"):
                yield Input(
                    placeholder="Source experiment key (specialists)",
                    id="dispatch-source",
                    disabled=True,
                )
                yield Input(
                    placeholder="Strategy · key=value, key=value",
                    id="dispatch-strategy",
                    disabled=not enabled,
                )
            yield Static("Command Preview", classes="section-title")
            yield Static("", id="dispatch-preview")
            with Horizontal(classes="filters"):
                yield Button("Run Command", id="dispatch-run", disabled=True)
                yield Button("Close (Esc)", id="control-close")
            yield Static("", id="control-result")

    def on_mount(self) -> None:
        self.query_one(
            "#control-dialog", VerticalScroll
        ).border_title = "Auxiliary Controls"
        self._update_preview()

    def _input(self, identifier: str) -> str:
        return self.query_one(f"#{identifier}", Input).value.strip()

    def _dispatch_values(self) -> tuple[str, str, str, Path | None, tuple[str, ...]]:
        design, key = self._input("dispatch-design"), self._input("dispatch-key")
        capability = str(self.query_one("#dispatch-capability", Select).value)
        source_key = self._input("dispatch-source")
        strategy = tuple(
            item.strip()
            for item in self._input("dispatch-strategy").split(",")
            if item.strip()
        )
        if not design or not key:
            raise ValueError(
                "Enter a design and a new experiment key to preview the command."
            )
        if capability != "orfs" and not source_key:
            raise ValueError(
                "Enter the registered source experiment key for the specialist."
            )
        source = (
            self.actions.result_path(design, source_key)
            if source_key and capability != "orfs"
            else None
        )
        return design, capability, key, source, strategy

    @on(
        Input.Changed,
        "#dispatch-design, #dispatch-key, #dispatch-strategy, #dispatch-source",
    )
    @on(Select.Changed, "#dispatch-capability")
    def _update_preview(self) -> None:
        button = self.query_one("#dispatch-run", Button)
        button.disabled = True
        try:
            self.actions.require_enabled()
            design, capability, key, source, strategy = self._dispatch_values()
            command = self.actions.build_dispatch_command(
                design, capability, key, source_result=source, strategy=strategy
            )
            preview = shlex.join(command)
            button.disabled = self._busy
        except (ActionUnavailableError, ValueError) as error:
            preview = str(error)
        self.query_one("#dispatch-preview", Static).update(Text(preview))

    @on(Select.Changed, "#dispatch-capability")
    def suggest_source(self, event: Select.Changed) -> None:
        source = self.query_one("#dispatch-source", Input)
        source.disabled = not self.actions.enabled or event.value == "orfs"
        if (
            not source.disabled
            and self.experiment
            and self.experiment.has_result
            and self._input("dispatch-design") == self.experiment.design
            and not self._input("dispatch-source")
        ):
            source.value = self.experiment.key

    def _banner(self, message: str, *, color: str = "#cbd5e1") -> None:
        widget = self.query_one("#control-result", Static)
        widget.update(Text(message, style=color))
        widget.scroll_visible(animate=False)

    @on(Input.Changed, "#control-run-id")
    def _reset_confirmation(self) -> None:
        if self._confirmation is not None:
            self._confirmation = None
            self.query_one("#control-cancel", Button).label = "Cancel Run"
            self.query_one("#control-retry", Button).label = "Retry Run"
            self.query_one("#control-confirmation", Static).display = False

    @on(Button.Pressed, "#control-cancel, #control-retry")
    def control_run(self, event: Button.Pressed) -> None:
        run_id = self._input("control-run-id")
        if not run_id:
            self._banner(
                "Enter a run ID or select a run in Execution.", color="#fbbf24"
            )
            return
        action = "cancel" if event.button.id == "control-cancel" else "retry"
        if self._confirmation != (action, run_id):
            self._reset_confirmation()
            self._confirmation = (action, run_id)
            event.button.label = f"Confirm {action.title()}"
            notice = self.query_one("#control-confirmation", Static)
            notice.update(Text(f"Press Confirm {action.title()} to {action} {run_id}."))
            notice.display = True
            return
        self._reset_confirmation()
        method = (
            self.actions.cancel_run if action == "cancel" else self.actions.retry_run
        )
        self._start(partial(method, run_id))

    @on(Button.Pressed, "#control-resume")
    def resume(self) -> None:
        self._start(
            partial(
                self.actions.resume_experiment,
                self._input("control-resume-design"),
                self._input("control-resume-key"),
            )
        )

    @on(Button.Pressed, "#dispatch-run")
    def dispatch(self) -> None:
        try:
            design, capability, key, source, strategy = self._dispatch_values()
        except ValueError as error:
            self._banner(str(error), color="#fb7185")
            return
        self._start(
            partial(
                self.actions.dispatch_run,
                design,
                capability,
                key,
                source_result=source,
                strategy=strategy,
            )
        )

    def _start(self, operation: Callable[[], Awaitable[ActionOutcome]]) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self._banner("Running local action…")
        self.app.run_worker(partial(self._execute, operation))

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for identifier in ("control-cancel", "control-retry", "control-resume"):
            self.query_one(f"#{identifier}", Button).disabled = (
                busy or not self.actions.enabled
            )
        self._update_preview()

    async def _execute(self, operation: Callable[[], Awaitable[ActionOutcome]]) -> None:
        app = self.app
        try:
            outcome = await operation()
        except (ActionUnavailableError, ValueError) as error:
            if self.is_attached:
                self._set_busy(False)
                self._banner(str(error), color="#fb7185")
            return
        if self.is_attached:
            self._set_busy(False)
            color = (
                "#fbbf24"
                if outcome.exit_code == 3
                else "#34d399"
                if outcome.ok
                else "#fb7185"
            )
            self._banner(
                f"{outcome.summary} · exit {outcome.exit_code}\n{outcome.detail}".strip(),
                color=color,
            )
        app.post_message(ActionFinished(outcome, control=True))

    @on(Button.Pressed, "#control-close")
    def close_controls(self) -> None:
        self.dismiss()
