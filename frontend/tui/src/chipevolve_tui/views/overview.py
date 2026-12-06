"""Deployment health, configured designs, and active alerts."""

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, Static

from ..client import TERMINAL_STATES
from ..models import (
    MISSING,
    AlertItem,
    ClusterHealthSummary,
    JsonObject,
    experiment_activity,
    format_memory,
    format_metric,
)
from ..widgets.agent_console import AgentConsole

WORKSPACES = {
    "experiments": ("2", "Experiments"),
    "runs": ("3", "Execution"),
    "agents": ("4", "Agents"),
    "snapshots": ("5", "Data"),
}


class OverviewView(Vertical):
    def __init__(self, console: AgentConsole) -> None:
        super().__init__(id="overview")
        self.agent_console = console

    def compose(self) -> ComposeResult:
        with Horizontal(id="home-hub"):
            with Vertical(id="home-overview"):
                with Vertical(id="home-launchers"):
                    for group in (("experiments", "runs"), ("agents", "snapshots")):
                        with Horizontal(classes="launcher-row"):
                            for view in group:
                                key, label = WORKSPACES[view]
                                yield Button(f"[{key}] {label}", id=f"launch-{view}")
                with Horizontal(id="health-cards"):
                    yield Static(
                        "Execution Foundation", id="ef-health", classes="health-card"
                    )
                    yield Static(
                        "Data Foundation", id="df-health", classes="health-card"
                    )
                yield DataTable(id="overview-designs", cursor_type="row")
                yield Static(
                    "Configured designs appear when the deployment is available.",
                    id="home-design-note",
                )
                yield DataTable(id="overview-alerts", cursor_type="row")
                yield Static("No active alerts.", id="home-alert-note")
            yield self.agent_console

    def on_mount(self) -> None:
        designs = self.query_one("#overview-designs", DataTable)
        designs.border_title = "Configured designs"
        designs.add_columns(
            "Design", "Nickname", "Top", "Platform", "Corner", "Clock (ns)"
        )
        alerts = self.query_one("#overview-alerts", DataTable)
        alerts.border_title = "Active alerts and pending experiments"
        alerts.add_columns("Severity", "Source", "Detail")

    def show_overview(
        self,
        health: ClusterHealthSummary,
        designs: list[JsonObject],
        alerts: list[AlertItem],
        experiments: list[JsonObject],
        runs: list[JsonObject],
    ) -> None:
        active_agents = {
            "query" if row["capability"] == "diagnose" else row["capability"]
            for row in experiments
            if experiment_activity(row)
            and row["capability"]
            in {"query", "diagnose", "flow", "dpl", "goal", "eco", "orfs"}
        }
        badges = {
            "experiments": str(len(experiments)),
            "runs": f"{sum(run['status'] not in TERMINAL_STATES for run in runs)} live",
            "agents": f"{len(active_agents)} active",
            "snapshots": format_metric(health.database.get("snapshots")),
        }
        for view, (key, label) in WORKSPACES.items():
            self.query_one(f"#launch-{view}", Button).label = Text(
                f"[{key}] {label} · {badges[view]}"
            )
        ef = self.query_one("#ef-health", Static)
        ef.border_title = "Execution Foundation"
        ef.update(
            Text(
                f"{health.ef_status} · {format_metric(health.active_workers)} active workers\n"
                f"{health.stale_workers} stale · {format_metric(health.queued)} queued\n"
                f"Capacity {format_metric(health.cpu_capacity)} cores / {format_memory(health.memory_capacity)}\n"
                f"Budget {format_metric(health.cpu_budget)} cores / {format_memory(health.memory_budget)}"
            )
        )
        df = self.query_one("#df-health", Static)
        df.border_title = "Data Foundation"
        db = health.database
        df.update(
            Text(
                f"{health.df_status} · {format_metric(db.get('snapshots'))} snapshots\n"
                f"DB {db.get('path', MISSING)}\n"
                f"Manifest {db.get('manifest_sha256', MISSING)}"
            )
        )
        for card, status in ((ef, health.ef_status), (df, health.df_status)):
            card.set_class(status == "ok", "healthy")
        table = self.query_one("#overview-designs", DataTable)
        self.query_one("#home-design-note", Static).display = not designs
        table.clear()
        for design in designs:
            table.add_row(
                *(
                    Text(str(design.get(key) or MISSING))
                    for key in ("design_id", "nickname", "top", "platform", "corner")
                ),
                format_metric(design.get("clock_period_ns")),
            )
        table = self.query_one("#overview-alerts", DataTable)
        self.query_one("#home-alert-note", Static).display = not alerts
        table.clear()
        for alert in alerts:
            color = "#fb7185" if alert.severity == "error" else "#fbbf24"
            table.add_row(
                Text(alert.severity, style=color),
                Text(alert.subject),
                Text(alert.message),
            )
