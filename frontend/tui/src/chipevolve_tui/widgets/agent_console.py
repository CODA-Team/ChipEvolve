"""Home conversation and live local Query Agent requests."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Literal

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.events import Resize
from textual.message import Message
from textual.widgets import Button, Input, RichLog, Static
from textual.worker import Worker

from ..actions import (
    READ_ONLY,
    ActionOutcome,
    ActionUnavailableError,
    LocalActionRunner,
)
from ..client import BffClient, BffError
from ..models import ClusterHealthSummary, experiment_activity, format_metric
from ..views.experiment_detail import ExperimentSelection

Role = Literal["YOU", "AGENT", "SYSTEM", "PENDING"]
_COLORS = {
    "YOU": "#67e8f9",
    "AGENT": "#34d399",
    "SYSTEM": "#cbd5e1",
    "PENDING": "#fbbf24",
}


class _Transcript(RichLog):
    _last_width: int | None = None

    def on_resize(self, event: Resize) -> None:
        if width := self.scrollable_content_region.width:
            self._last_width = width
        super().on_resize(event)

    def append_entry(self, entry: Text) -> None:
        # Controls and diagnoses can complete while Home is hidden.
        self.write(
            entry,
            width=None if self.scrollable_content_region.width else self._last_width,
        )


class ActionFinished(Message):
    def __init__(self, outcome: ActionOutcome, *, control: bool = False) -> None:
        super().__init__()
        self.outcome, self.from_controls = outcome, control


class AgentConsole(Vertical):
    def __init__(self, client: BffClient, actions: LocalActionRunner) -> None:
        super().__init__(id="agent-console")
        self.client, self.actions = client, actions
        self.target: ExperimentSelection | None = None
        self.reference_key: str | None = None
        self.design_filter: str | None = None
        self._worker: Worker[None] | None = None

    def compose(self) -> ComposeResult:
        yield Static("", id="agent-target")
        yield _Transcript(id="agent-transcript", wrap=True, min_width=1, max_lines=1000)
        with Horizontal(classes="filters"):
            yield Input(placeholder="Ask a question or /help", id="agent-input")
            yield Button("Send", id="agent-send")

    def on_mount(self) -> None:
        self.border_title = "Agent Dialog & Feedback"
        self._show_target()
        self.write(
            "SYSTEM",
            "Pick an experiment and press c to ask about it. Type /help for console commands.",
        )
        if not self.actions.enabled:
            self.write("SYSTEM", READ_ONLY)

    def set_target(
        self,
        design_id: str,
        key: str,
        *,
        has_result: bool,
        reference_key: str | None = None,
    ) -> None:
        self.target = ExperimentSelection(design_id, key, has_result)
        self.reference_key = reference_key
        self._show_target()
        self.query_one("#agent-input", Input).focus()

    def _show_target(self) -> None:
        target = (
            f"{self.target.design}/{self.target.key}"
            if self.target
            else "Choose an experiment"
        )
        if self.reference_key:
            target += f" vs {self.reference_key}"
        badge = "LOCAL ACTIVE" if self.actions.enabled else "READ-ONLY"
        color = "#34d399" if self.actions.enabled else "#fbbf24"
        text = Text(f"Target: {target}  ", style="#cbd5e1")
        text.append(badge, style=f"bold {color}")
        self.query_one("#agent-target", Static).update(text)

    def write(self, role: Role, content: str) -> None:
        self.query_one("#agent-transcript", _Transcript).append_entry(
            Text.assemble((f"[{role}] ", f"bold {_COLORS[role]}"), content)
        )

    def show_outcome(self, outcome: ActionOutcome, *, control: bool = False) -> None:
        role: Role = (
            "PENDING"
            if outcome.exit_code == 3
            else "AGENT"
            if outcome.ok and not control
            else "SYSTEM"
        )
        message = (
            f"{outcome.summary} (exit {outcome.exit_code})"
            if control or not outcome.ok
            else outcome.summary
        )
        self.write(role, message)
        if outcome.citations:
            self.write(
                "AGENT",
                "Evidence\n" + "\n".join(f"• {item}" for item in outcome.citations),
            )
        if not control and not outcome.ok and outcome.detail:
            self.write(role, outcome.detail)

    @on(Input.Submitted, "#agent-input")
    @on(Button.Pressed, "#agent-send")
    def submit(self) -> None:
        field = self.query_one("#agent-input", Input)
        text = field.value.strip()
        if not text:
            return
        if self._worker and not self._worker.is_finished and text != "/clear":
            self.write("SYSTEM", "Wait for the current request to finish.")
            return
        field.clear()
        field.focus()
        if text == "/clear":
            self.query_one("#agent-transcript", RichLog).clear()
            return
        self.write("YOU", text)
        if text == "/help":
            self.write(
                "SYSTEM",
                "/target design/key · bind an experiment\n/status · refresh cluster and experiment status\n/clear · clear the transcript\nAsk a question about a registered result in local mode.",
            )
        else:
            self._worker = self.run_worker(partial(self._respond, text))

    async def _respond(self, text: str) -> None:
        try:
            command, _, argument = text.partition(" ")
            if command == "/target":
                parts = argument.strip().split("/")
                if len(parts) != 2 or not all(parts):
                    self.write(
                        "SYSTEM", "Use /target design/key to bind an experiment."
                    )
                    return
                detail = await self.client.experiment_detail(*parts)
                self.set_target(*parts, has_result=detail["has_result"])
                self.write(
                    "SYSTEM",
                    "Target bound."
                    if detail["has_result"]
                    else "Target bound. Ask once its result is registered.",
                )
            elif text == "/status":
                health, experiments = await asyncio.gather(
                    self.client.health(), self.client.experiments(self.design_filter)
                )
                cluster = ClusterHealthSummary.from_payload(health)
                active = [
                    row
                    for row in experiments["experiments"]
                    if experiment_activity(row)
                ]
                names = ", ".join(
                    f"{row['design_id']}/{row['key']}" for row in active[:5]
                )
                self.write(
                    "SYSTEM",
                    f"EF {cluster.ef_status} · DF {cluster.df_status} · "
                    f"{format_metric(cluster.active_workers)} workers · {format_metric(cluster.queued)} queued\n"
                    f"{len(active)} active/pending of {len(experiments['experiments'])} experiments"
                    + (f" · {names}" if names else ""),
                )
            elif text.startswith("/"):
                self.write(
                    "SYSTEM", "Unknown command. Type /help for available commands."
                )
            elif not self.actions.enabled:
                self.write("SYSTEM", READ_ONLY)
            elif self.target is None or not self.target.has_result:
                self.write(
                    "SYSTEM",
                    "Choose a completed experiment with c or /target design/key before asking.",
                )
            else:
                outcome = await self.actions.ask_agent(
                    self.target.design,
                    self.target.key,
                    text,
                    reference_key=self.reference_key,
                )
                self.show_outcome(outcome)
                self.post_message(ActionFinished(outcome))
        except (ActionUnavailableError, BffError, ValueError) as error:
            self.write("SYSTEM", str(error))
