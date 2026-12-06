"""Specialist roster, scoped experiment history, and saved receipts."""

from __future__ import annotations

import asyncio
from collections import Counter

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Static
from textual.worker import Worker

from ..client import BffClient, BffError, JsonObject
from ..models import MISSING, experiment_activity
from .experiment_detail import (
    AskAgent,
    ExperimentJump,
    ExperimentSelection,
    experiment_run_id,
    preferred_snapshot,
    receipt_text,
)

_ROSTER = {
    "query": ("Query / Diagnose", "Cited facts and supplemental STA"),
    "flow": ("Flow", "ORFS place, CTS and route recipes"),
    "dpl": ("DPLEvolve", "OpenROAD detailed placement"),
    "goal": ("GoalEvolve", "OpenROAD rsz / rmp"),
    "eco": ("Timing ECO", "Post-route Tcl ECO"),
    "orfs": ("ORFS", "Baseline physical execution"),
}


class AgentsView(Vertical):
    def __init__(self, client: BffClient) -> None:
        super().__init__(id="agents")
        self.client = client
        self.capability = "query"
        self._rows: dict[str, JsonObject] = {}
        self._visible: list[str] = []
        self._details: dict[str, JsonObject] = {}
        self._errors: dict[str, str] = {}
        self._worker: Worker[None] | None = None
        self._selected: str | None = None

    def compose(self) -> ComposeResult:
        yield DataTable(id="agent-roster", cursor_type="row", zebra_stripes=True)
        with Horizontal(id="agent-workbench"):
            with Vertical(id="agent-history"):
                yield DataTable(
                    id="agent-experiments", cursor_type="row", zebra_stripes=True
                )
                yield Static("", id="agent-history-note", classes="notice")
            with Vertical(id="agent-receipts"):
                with Horizontal(classes="filters"):
                    yield Button("Ask Agent (Home)", id="agent-ask", disabled=True)
                    yield Button("Open Run [3]", id="agent-run", disabled=True)
                    yield Button(
                        "Open Snapshot [5]", id="agent-snapshot", disabled=True
                    )
                with VerticalScroll(id="agent-inspector"):
                    yield Static(
                        "Select a specialist to inspect its experiment receipts.",
                        id="agent-detail",
                    )

    def on_mount(self) -> None:
        roster = self.query_one("#agent-roster", DataTable)
        roster.border_title = "Specialist roster"
        roster.add_columns(
            "Agent",
            "Edit surface",
            "Total",
            "Active/Pending",
            "Succeeded",
            "Failed",
            "Latest experiment",
        )
        experiments = self.query_one("#agent-experiments", DataTable)
        experiments.border_title = "Specialist experiments"
        experiments.add_columns("Key", "Design", "Status")
        experiments.add_column("Strategy", key="strategy")
        experiments.add_column("Updated")
        self.query_one(
            "#agent-inspector", VerticalScroll
        ).border_title = "Internal workbench"
        self._show_roster()
        self._show_experiments()

    @staticmethod
    def _capability(row: JsonObject) -> str:
        return "query" if row["capability"] == "diagnose" else row["capability"]

    def show_rows(self, rows: list[JsonObject]) -> None:
        updated = {f"{row['design_id']}/{row['key']}": row for row in rows}
        if updated != self._rows:
            self.stop_detail_reads()
            self._details = {
                key: detail
                for key, detail in self._details.items()
                if key in updated and self._rows[key] == updated[key]
            }
            self._rows = updated
            self._show_roster()
            self._show_experiments()
        self._ensure_details()

    def _show_roster(self) -> None:
        roster = self.query_one("#agent-roster", DataTable)
        roster.clear()
        grouped = {cap: [] for cap in _ROSTER}
        for row in self._rows.values():
            if (cap := self._capability(row)) in grouped:
                grouped[cap].append(row)
        for cap, (name, surface) in _ROSTER.items():
            rows = grouped[cap]
            status = Counter(row["status"].get("status") for row in rows)
            latest = max(rows, key=lambda row: row.get("updated_at", ""), default=None)
            roster.add_row(
                name,
                surface,
                len(rows),
                sum(experiment_activity(row) for row in rows),
                status["succeeded"],
                status["failed"] + status["timed_out"],
                Text(f"{latest['design_id']}/{latest['key']}" if latest else MISSING),
                key=cap,
            )
        roster.move_cursor(row=list(_ROSTER).index(self.capability), scroll=False)

    @on(DataTable.RowHighlighted, "#agent-roster")
    def choose_specialist(self, event: DataTable.RowHighlighted) -> None:
        cap = list(_ROSTER)[event.data_table.cursor_row]
        if event.row_key.value == cap and cap != self.capability:
            self.capability = cap
            self.stop_detail_reads()
            self._show_experiments()
            self._ensure_details()

    def _show_experiments(self) -> None:
        table = self.query_one("#agent-experiments", DataTable)
        table.clear()
        self._visible = sorted(
            (
                key
                for key, row in self._rows.items()
                if self._capability(row) == self.capability
            ),
            key=lambda key: self._rows[key].get("updated_at", ""),
            reverse=True,
        )
        for key in self._visible:
            row = self._rows[key]
            table.add_row(
                Text(row["key"]),
                Text(row["design_id"]),
                Text(row["status"]["status"]),
                self._strategy(key),
                row.get("updated_at", MISSING),
                key=key,
            )
        if self._selected not in self._visible:
            self._selected = next(iter(self._visible), None)
        if self._selected:
            table.move_cursor(row=self._visible.index(self._selected), scroll=False)
        note = self.query_one("#agent-history-note", Static)
        note.display = not self._visible
        note.update(
            "No saved experiments for this specialist in the current design scope."
        )
        self._show_inspector()

    def _strategy(self, key: str) -> Text:
        if key not in self._details:
            return Text(
                "Unavailable" if key in self._errors else "Loading…", style="#94a3b8"
            )
        strategy = self._details[key].get("request", {}).get("strategy") or {}
        return Text(
            ", ".join(f"{name}={value}" for name, value in strategy.items())
            or "Default"
        )

    @on(DataTable.RowHighlighted, "#agent-experiments")
    def choose_experiment(self, event: DataTable.RowHighlighted) -> None:
        index = event.data_table.cursor_row
        if index < len(self._visible) and event.row_key.value == self._visible[index]:
            self._selected = self._visible[index]
            self.query_one("#agent-inspector", VerticalScroll).scroll_home(
                animate=False
            )
            self._show_inspector()

    def _ensure_details(self) -> None:
        if (self._worker is None or self._worker.is_finished) and any(
            key not in self._details for key in self._visible
        ):
            self._worker = self.run_worker(self._load_details)

    def stop_detail_reads(self) -> None:
        if self._worker:
            self._worker.cancel()
            self._worker = None
        self._errors.clear()

    async def _load_details(self) -> None:
        keys = [key for key in self._visible if key not in self._details]
        if self._selected in keys:
            keys.remove(self._selected)
            keys.insert(0, self._selected)
        for start in range(0, len(keys), 4):
            await asyncio.gather(
                *(self._load_detail(key) for key in keys[start : start + 4])
            )

    async def _load_detail(self, key: str) -> None:
        row = self._rows[key]
        try:
            self._details[key] = await self.client.experiment_detail(
                row["design_id"], row["key"]
            )
        except BffError as error:
            self._errors[key] = str(error)
        self.query_one("#agent-experiments", DataTable).update_cell(
            key,
            "strategy",
            self._strategy(key),
            update_width=True,
        )
        if key == self._selected:
            self._show_inspector()

    @property
    def selection(self) -> ExperimentSelection | None:
        if self._selected is None:
            return None
        row = self._details.get(self._selected, self._rows[self._selected])
        return ExperimentSelection(row["design_id"], row["key"], row["has_result"])

    @property
    def detail(self) -> JsonObject:
        return self._details.get(self._selected, {}) if self._selected else {}

    def _show_inspector(self) -> None:
        detail = self.detail
        message = "Choose a specialist with saved experiments to inspect its workbench."
        if self._selected:
            message = self._errors.get(self._selected, "Loading experiment receipts…")
        self.query_one("#agent-detail", Static).update(
            receipt_text(detail, strategy_first=True) if detail else Text(message)
        )
        self.query_one("#agent-ask", Button).disabled = self.selection is None
        self.query_one("#agent-run", Button).disabled = not experiment_run_id(detail)
        self.query_one("#agent-snapshot", Button).disabled = not self._snapshot()

    def _snapshot(self) -> str | None:
        return preferred_snapshot(
            (self.detail.get("result") or {}).get("snapshot_ids") or {}
        )

    @on(Button.Pressed, "#agent-ask")
    def ask(self) -> None:
        if selection := self.selection:
            self.post_message(AskAgent(selection))

    @on(Button.Pressed, "#agent-run")
    @on(Button.Pressed, "#agent-snapshot")
    def open_related(self, event: Button.Pressed) -> None:
        self.jump("runs" if event.button.id == "agent-run" else "snapshots")

    def jump(self, view: str) -> None:
        if selection := self.selection:
            identifier = (
                experiment_run_id(self.detail) if view == "runs" else self._snapshot()
            )
            if identifier:
                self.post_message(ExperimentJump(view, selection.design, identifier))
