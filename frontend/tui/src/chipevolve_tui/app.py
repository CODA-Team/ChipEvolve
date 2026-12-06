"""Textual shell, navigation, and periodic BFF reads."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, ContentSwitcher, DataTable, Footer, Input, Static
from textual.worker import Worker

from .actions import LocalActionRunner
from .client import BffClient, BffError, JsonObject
from .models import AlertItem, ClusterHealthSummary, extract_alerts
from .views.agents import AgentsView
from .views.experiment_detail import AskAgent, ExperimentJump, experiment_run_id
from .views.experiments import ExperimentsView
from .views.overview import WORKSPACES, OverviewView
from .views.runs import RunsView
from .views.snapshots import SnapshotsView
from .widgets.agent_console import ActionFinished, AgentConsole
from .widgets.controls_modal import ControlsModal
from .widgets.help_modal import HelpModal
from .widgets.status_bar import StatusBar

_VIEW_TABLES = {
    "overview": "#overview-designs",
    "experiments": "#qor-table",
    "runs": "#run-table",
    "agents": "#agent-roster",
    "snapshots": "#snapshot-table",
}
_FILTERS = {
    "overview": "#agent-input",
    "experiments": "#experiment-filter",
    "runs": "#run-design",
    "snapshots": "#snapshot-design",
}


class ChipEvolveApp(App[None]):
    CSS_PATH = "styles.tcss"
    TITLE = "ChipEvolve"
    BINDINGS = [
        Binding("1", "view('overview')", "Home", show=False),
        Binding("2", "view('experiments')", "Experiments", show=False),
        Binding("3", "view('runs')", "Execution", show=False),
        Binding("4", "view('agents')", "Agents", show=False),
        Binding("5", "view('snapshots')", "Data", show=False),
        Binding("escape", "back", "Home", show=False, priority=True),
        Binding("question_mark", "help", "Help", show=False),
        Binding("a", "controls", "Controls", show=False),
        Binding("c", "ask_agent", "Ask Agent"),
        Binding("r", "refresh_view", "Refresh"),
        Binding("slash", "focus_filter", "Filter", key_display="/"),
        Binding("b", "baseline", "Reference"),
        Binding("g", "go_to_run", "Run", show=False),
        Binding("s", "go_to_snapshot", "Snapshot", show=False),
        Binding("p", "pause_tail", "Pause / resume"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(
        self,
        client: BffClient,
        *,
        poll_seconds: float = 5.0,
        design: str | None = None,
        action_runner: LocalActionRunner | None = None,
    ) -> None:
        super().__init__()
        self.client = client
        self.poll_seconds = poll_seconds
        self.design = design
        self.run_status: str | None = None
        self.snapshot_run: str | None = None
        self.active_view = "overview"
        self.action_runner = action_runner or LocalActionRunner(None)
        self.agent_console = AgentConsole(client, self.action_runner)
        self.overview = OverviewView(self.agent_console)
        self.experiments_view = ExperimentsView(client)
        self.runs_view = RunsView(client)
        self.agents_view = AgentsView(client)
        self.snapshots_view = SnapshotsView(client)
        self._health: JsonObject = {}
        self._experiments: list[JsonObject] = []
        self._runs: list[JsonObject] = []
        self._designs: list[JsonObject] = []
        self._poll: Worker[None] | None = None

    def compose(self) -> ComposeResult:
        yield StatusBar(id="status-bar")
        with Horizontal(id="navigation"):
            for tab, (key, label) in {"overview": ("1", "Home"), **WORKSPACES}.items():
                yield Button(
                    f"{key} {label}",
                    id=f"nav-{tab}",
                    classes="active" if tab == self.active_view else "",
                )
            yield Static("", id="nav-spacer")
            yield Button("a Controls", id="nav-controls")
            yield Button("? Help", id="nav-help")
        yield Static("Home", id="breadcrumb")
        yield Static("", id="api-notice", classes="notice")
        with ContentSwitcher(initial=self.active_view, id="views"):
            yield self.overview
            yield self.experiments_view
            yield self.runs_view
            yield self.agents_view
            yield self.snapshots_view
        yield Footer()

    def on_mount(self) -> None:
        self._sync_design()
        self._show_status([])
        self._request_refresh()
        self.set_interval(self.poll_seconds, self._poll_active_view)

    async def on_unmount(self) -> None:
        await self.client.aclose()

    @property
    def workspace(self) -> Screen:
        return self.default_screen

    def _poll_active_view(self) -> None:
        if self._poll is None or self._poll.is_finished:
            self._request_refresh()

    def _request_refresh(self) -> None:
        self._poll = self.run_worker(self._refresh, group="refresh", exclusive=True)

    async def _refresh(self) -> None:
        requests: dict[str, Coroutine[Any, Any, JsonObject]] = {
            "health": self.client.health(),
            "experiments": self.client.experiments(self.design),
            "runs": self.client.runs(design_id=self.design),
        }
        if self.active_view == "overview":
            requests["designs"] = self.client.designs()
        if self.active_view == "runs" and (
            self.run_status or self.runs_view.page_offset
        ):
            requests["filtered runs"] = self.client.runs(
                design_id=self.design,
                status=self.run_status,
                offset=self.runs_view.page_offset,
            )
        results = dict(
            zip(
                requests,
                await asyncio.gather(*requests.values(), return_exceptions=True),
                strict=True,
            )
        )
        alerts: list[AlertItem] = []
        for name, result in results.items():
            if isinstance(result, BffError):
                alerts.append(AlertItem("error", name, str(result)))
                if name == "health":
                    self._health = {}
            elif isinstance(result, BaseException):
                raise result
            elif name == "health":
                self._health = result
            elif name == "experiments":
                self._experiments = result["experiments"]
            elif name == "runs":
                self._runs = result["runs"]
            elif name == "designs":
                self._designs = result["designs"]
        notice = self.workspace.query_one("#api-notice", Static)
        notice.update(
            Text(
                " · ".join(f"{item.subject}: {item.message}" for item in alerts),
                style="#fb7185",
            )
        )
        notice.display = bool(alerts)
        self._show_status(alerts)
        if self.active_view == "experiments":
            previous = self.experiments_view.selected
            self.experiments_view.show_rows(self._experiments)
            if previous is not None and previous == self.experiments_view.selected:
                self.experiments_view.refresh_detail()
        elif self.active_view == "runs":
            result = results.get("filtered runs", results["runs"])
            if isinstance(result, dict):
                self.runs_view.show_rows(result["runs"])
        elif self.active_view == "agents":
            self.agents_view.show_rows(self._experiments)
        elif self.active_view == "snapshots":
            await self.snapshots_view.load_catalog(self.design, self.snapshot_run)

    def _show_status(self, errors: list[AlertItem]) -> None:
        health = ClusterHealthSummary.from_payload(self._health)
        alerts = [*errors, *extract_alerts(self._health, self._experiments, self._runs)]
        self.workspace.query_one(StatusBar).show_health(
            health, self.design, len(alerts)
        )
        if self.active_view == "overview":
            self.overview.show_overview(
                health,
                self._designs or self._health.get("designs", []),
                alerts,
                self._experiments,
                self._runs,
            )

    def action_view(self, view: str, *, refresh: bool = True) -> None:
        if view == self.active_view:
            return
        if self.active_view == "runs":
            self.runs_view.stop_tail()
        elif self.active_view == "agents":
            self.agents_view.stop_detail_reads()
        self.active_view = view
        self.workspace.query_one(ContentSwitcher).current = view
        breadcrumb = "Home" if view == "overview" else f"Home  ›  {WORKSPACES[view][1]}"
        self.workspace.query_one("#breadcrumb", Static).update(breadcrumb)
        for tab in _VIEW_TABLES:
            self.workspace.query_one(f"#nav-{tab}", Button).set_class(
                tab == view, "active"
            )
        self.workspace.query_one(_VIEW_TABLES[view], DataTable).focus()
        self.refresh_bindings()
        if refresh:
            if view == "runs":
                self.runs_view.start_tail()
            self._request_refresh()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "focus_filter":
            return self.active_view in _FILTERS
        if action == "baseline":
            return self.active_view == "experiments"
        if action == "pause_tail":
            return self.active_view == "runs"
        if action in {"ask_agent", "go_to_run", "go_to_snapshot"}:
            return self.active_view in {"experiments", "agents"}
        if action == "back":
            return not isinstance(self.screen, ModalScreen)
        return True

    def action_refresh_view(self) -> None:
        if self.active_view == "runs":
            self.runs_view.start_tail(manual=True)
        elif self.active_view == "snapshots":
            self.snapshots_view.refresh_snapshot()
        self._request_refresh()

    def action_focus_filter(self) -> None:
        self.workspace.query_one(_FILTERS[self.active_view], Input).focus()

    def action_back(self) -> None:
        if isinstance(self.focused, Input):
            self.workspace.query_one(_VIEW_TABLES[self.active_view], DataTable).focus()
        elif self.active_view != "overview":
            self.action_view("overview")

    def action_help(self) -> None:
        if self.screen is self.workspace:
            self.push_screen(HelpModal())

    def action_controls(self) -> None:
        if self.screen is not self.workspace:
            return
        if self.active_view == "agents":
            selection = self.agents_view.selection
            detail = self.agents_view.detail
        elif self.active_view == "experiments":
            selection = self.experiments_view.selection
            detail = self.experiments_view.detail
        else:
            selection = self.agent_console.target or self.experiments_view.selection
            detail = {}
        self.push_screen(
            ControlsModal(
                self.action_runner,
                run_id=experiment_run_id(detail) or self.runs_view.run_id,
                design=self.design,
                experiment=selection,
            )
        )

    def action_ask_agent(self) -> None:
        if self.active_view == "agents":
            self.agents_view.ask()
        else:
            self.experiments_view.ask()

    def action_baseline(self) -> None:
        self.experiments_view.toggle_reference()

    def action_go_to_run(self) -> None:
        view = (
            self.agents_view if self.active_view == "agents" else self.experiments_view
        )
        view.jump("runs")

    def action_go_to_snapshot(self) -> None:
        view = (
            self.agents_view if self.active_view == "agents" else self.experiments_view
        )
        view.jump("snapshots")

    def action_pause_tail(self) -> None:
        self.runs_view.toggle_pause()

    @on(Button.Pressed, "#navigation Button, #home-launchers Button")
    def navigate(self, event: Button.Pressed) -> None:
        identifier = event.button.id
        if identifier == "nav-controls":
            self.action_controls()
        elif identifier == "nav-help":
            self.action_help()
        elif identifier is not None:
            self.action_view(identifier.split("-", 1)[1])

    def _sync_design(self) -> None:
        self.agent_console.design_filter = self.design
        for field in self.workspace.query(".design-filter").results(Input):
            field.value = self.design or ""

    def _set_design(self, design: str | None) -> None:
        if self.design == design:
            return
        self.design = design
        self._experiments, self._runs = [], []
        self.experiments_view.show_rows([])
        self.agents_view.show_rows([])
        self.runs_view.select_run(None)
        self.runs_view.page_offset = 0
        self.runs_view.show_rows([])
        self.snapshots_view.reset_catalog()
        self._sync_design()
        self._show_status([])

    @on(Input.Submitted, ".design-filter")
    def filter_design(self, event: Input.Submitted) -> None:
        self._set_design(event.value.strip() or None)
        self._sync_design()
        self._request_refresh()

    @on(Input.Submitted, "#run-status-filter")
    def filter_runs(self, event: Input.Submitted) -> None:
        self.run_status = event.value.strip() or None
        self.runs_view.page_offset = 0
        self.runs_view.select_run(None)
        self.runs_view.show_rows([])
        self._request_refresh()

    @on(Button.Pressed, "#runs-prev")
    @on(Button.Pressed, "#runs-next")
    def paginate_runs(self, event: Button.Pressed) -> None:
        self.runs_view.page_offset += 100 if event.button.id == "runs-next" else -100
        self.runs_view.select_run(None)
        self.runs_view.show_rows([])
        self._request_refresh()

    @on(Input.Submitted, "#snapshot-run-filter")
    def filter_snapshots(self, event: Input.Submitted) -> None:
        self.snapshot_run = event.value.strip() or None
        self.snapshots_view.reset_catalog()
        self._request_refresh()

    @on(ExperimentJump)
    def jump(self, event: ExperimentJump) -> None:
        self._set_design(event.design)
        self.action_view(event.view, refresh=False)
        if event.view == "runs":
            self.run_status = None
            self.runs_view.page_offset = 0
            self.workspace.query_one("#run-status-filter", Input).value = ""
            self.runs_view.select_run(event.identifier, pinned=True)
        else:
            self.snapshot_run = None
            self.workspace.query_one("#snapshot-run-filter", Input).value = ""
            self.snapshots_view.select_snapshot(event.identifier, pinned=True)
        self._request_refresh()

    @on(AskAgent)
    def bind_agent(self, event: AskAgent) -> None:
        target = event.selection
        reference = self.experiments_view.reference
        baseline = (
            reference.key
            if reference
            and reference.design_id == target.design
            and reference.key != target.key
            and reference.has_result
            else None
        )
        self.action_view("overview")
        self.agent_console.set_target(
            target.design,
            target.key,
            has_result=target.has_result,
            reference_key=baseline,
        )

    @on(ActionFinished)
    def refresh_after_action(self, event: ActionFinished) -> None:
        if event.from_controls:
            self.agent_console.show_outcome(event.outcome, control=True)
        self.action_refresh_view()
