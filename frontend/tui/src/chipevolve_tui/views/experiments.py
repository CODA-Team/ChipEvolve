"""Experiment filters, QoR comparison, and receipt inspection."""

from __future__ import annotations

from functools import partial

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Select, Static

from ..client import BffClient, BffError
from ..models import MISSING, ExperimentRow, JsonObject, compute_delta, format_metric
from .experiment_detail import (
    AskAgent,
    ExperimentJump,
    ExperimentSelection,
    experiment_run_id,
    preferred_snapshot,
    receipt_text,
)

_METRICS = (
    ("Setup WNS (ns)", "setup_wns", True),
    ("Setup TNS (ns)", "setup_tns", True),
    ("Hold WNS (ns)", "hold_wns", True),
    ("Hold TNS (ns)", "hold_tns", True),
    ("Power (W)", "power", False),
    ("Area (µm²)", "area", False),
    ("DRC", "route_drc", False),
)
_DELTA_STYLE = {
    "better": "#34d399",
    "worse": "#fb7185",
    "neutral": "#cbd5e1",
    "na": "#94a3b8",
}


class ExperimentsView(Vertical):
    def __init__(self, client: BffClient) -> None:
        super().__init__(id="experiments")
        self.client = client
        self._rows: dict[str, ExperimentRow] = {}
        self._visible: list[str] = []
        self.selected: str | None = None
        self.reference: ExperimentRow | None = None
        self.detail: JsonObject = {}

    def compose(self) -> ComposeResult:
        with Horizontal(classes="filters"):
            yield Input(
                placeholder="Design ID · Enter",
                classes="design-filter",
                id="experiment-design",
            )
            yield Input(placeholder="Capability", id="capability-filter")
            yield Input(placeholder="Search experiments", id="experiment-filter")
        note = Static("", id="experiment-reference", classes="notice")
        note.display = False
        yield note
        yield DataTable(id="qor-table", cursor_type="row", zebra_stripes=True)
        with Horizontal(classes="filters"):
            yield Button("Ask Agent [c]", id="experiment-ask", disabled=True)
            yield Button("Run (g)", id="experiment-run", disabled=True)
            yield Button("Snapshot (s)", id="experiment-snapshot", disabled=True)
            yield Select(
                [], prompt="Snapshot source", id="experiment-snapshot-id", disabled=True
            )
        with VerticalScroll(id="experiment-inspector"):
            yield Static(
                "Experiments appear here when the deployment records a request. Use the filters to narrow the list.",
                id="experiment-detail",
            )

    def on_mount(self) -> None:
        self.query_one("#qor-table", DataTable).border_title = "QoR leaderboard"
        self.query_one(
            "#experiment-inspector", VerticalScroll
        ).border_title = "Experiment detail"
        self._render_table()

    def show_rows(self, payload: list[JsonObject]) -> None:
        rows = {
            f"{item['design_id']}/{item['key']}": ExperimentRow.from_payload(item)
            for item in payload
        }
        if rows != self._rows:
            self._rows = rows
            self._render_table()

    def _render_table(self) -> None:
        table = self.query_one("#qor-table", DataTable)
        cap = self.query_one("#capability-filter", Input).value.strip().casefold()
        search = self.query_one("#experiment-filter", Input).value.strip().casefold()
        old = self.selected
        table.clear(columns=True)
        table.add_columns("Design", "Key", "Cap", "Status")
        for label, _, _ in _METRICS:
            table.add_column(label)
            if self.reference is not None:
                table.add_column("Δ")
        table.add_column("Feasible")
        self._visible = []
        for key, row in self._rows.items():
            if cap not in row.capability.casefold() or search not in (
                f"{key} {row.capability} {row.status}".casefold()
            ):
                continue
            self._visible.append(key)
            table.add_row(*self._cells(row), key=key)
        selected = old if old in self._visible else next(iter(self._visible), None)
        if selected is not None:
            table.move_cursor(row=self._visible.index(selected), scroll=False)
        self._select(selected)

    def _cells(self, row: ExperimentRow) -> list[str | Text]:
        reference = self.reference
        if reference is not None:
            reference = self._rows.get(
                f"{reference.design_id}/{reference.key}", reference
            )
        is_reference = reference is row
        status_color = {
            "succeeded": "#34d399",
            "failed": "#fb7185",
            "in_progress": "#fbbf24",
            "pending": "#fbbf24",
        }.get(row.status, "#cbd5e1")
        reference_style = "bold #67e8f9" if is_reference else ""
        cells: list[str | Text] = [
            Text(row.design_id, style=reference_style),
            Text(f"★ {row.key}" if is_reference else row.key, style=reference_style),
            Text(row.capability, style=reference_style),
            Text(row.status, style=status_color),
        ]
        for _, field, higher in _METRICS:
            value = getattr(row.qor, field)
            cells.append(format_metric(value))
            if reference is not None:
                delta = compute_delta(
                    value,
                    getattr(reference.qor, field),
                    higher_is_better=higher,
                )
                cells.append(Text(delta.text, style=_DELTA_STYLE[delta.polarity]))
        feasible = {
            True: Text("yes", style="#34d399"),
            False: Text("no", style="#fb7185"),
        }
        cells.append(feasible.get(row.final_feasible, MISSING))
        if is_reference:
            return [
                Text(cell, style="bold #67e8f9") if isinstance(cell, str) else cell
                for cell in cells
            ]
        return cells

    @on(Input.Changed, "#capability-filter")
    @on(Input.Changed, "#experiment-filter")
    def filter_rows(self) -> None:
        self._render_table()

    @on(DataTable.RowHighlighted, "#qor-table")
    def highlight(self, event: DataTable.RowHighlighted) -> None:
        table = self.query_one("#qor-table", DataTable)
        if (
            table.cursor_row < len(self._visible)
            and event.row_key.value == self._visible[table.cursor_row]
        ):
            self._select(event.row_key.value)

    def _select(self, key: str | None) -> None:
        if key == self.selected:
            return
        self.selected = key
        self.detail = {}
        self._show_detail(
            "Loading experiment receipts…"
            if key
            else "No matching experiments. Clear a filter to broaden the search."
        )
        self.query_one("#experiment-inspector", VerticalScroll).scroll_home(
            animate=False
        )
        self.refresh_detail()

    def refresh_detail(self) -> None:
        if self.selected is not None:
            self.run_worker(
                partial(self._load_detail, self.selected),
                group="detail",
                exclusive=True,
            )
        else:
            self.workers.cancel_group(self, "detail")

    async def _load_detail(self, key: str) -> None:
        row = self._rows[key]
        try:
            detail = await self.client.experiment_detail(row.design_id, row.key)
        except BffError as error:
            if key == self.selected:
                self.detail = {}
                self._show_detail(str(error))
            return
        if key == self.selected and detail != self.detail:
            self.detail = detail
            self._show_detail()

    @property
    def selection(self) -> ExperimentSelection | None:
        if self.selected is None:
            return None
        row = self._rows[self.selected]
        return ExperimentSelection(
            row.design_id, row.key, self.detail.get("has_result", row.has_result)
        )

    def _show_detail(self, message: str = "") -> None:
        detail = self.detail
        result = detail.get("result") or {}
        snapshots = result.get("snapshot_ids") or {}
        selector = self.query_one("#experiment-snapshot-id", Select)
        previous = selector.value
        selector.set_options(
            (f"{mode} · {key}", key) for mode, key in snapshots.items()
        )
        if snapshots:
            selector.value = (
                previous
                if previous in snapshots.values()
                else preferred_snapshot(snapshots)
            )
        selector.disabled = not snapshots
        self.query_one("#experiment-run", Button).disabled = not experiment_run_id(
            detail
        )
        self.query_one("#experiment-snapshot", Button).disabled = not snapshots
        self.query_one("#experiment-ask", Button).disabled = self.selection is None
        self.query_one("#experiment-detail", Static).update(
            Text(message) if message else receipt_text(detail)
        )

    def toggle_reference(self) -> None:
        if self.selected is None:
            return
        row = self._rows[self.selected]
        self.reference = (
            None
            if self.reference is not None
            and (row.design_id, row.key)
            == (self.reference.design_id, self.reference.key)
            else row
        )
        label = f"Reference · {row.design_id}/{row.key}" if self.reference else ""
        reference = self.query_one("#experiment-reference", Static)
        reference.update(Text(label))
        reference.display = bool(label)
        self._render_table()

    def jump(self, target: str) -> None:
        if self.selected is None:
            return
        value = (
            experiment_run_id(self.detail)
            if target == "runs"
            else self.query_one("#experiment-snapshot-id", Select).value
        )
        if isinstance(value, str):
            self.post_message(
                ExperimentJump(target, self._rows[self.selected].design_id, value)
            )

    @on(Button.Pressed, "#experiment-run")
    def jump_run(self) -> None:
        self.jump("runs")

    @on(Button.Pressed, "#experiment-snapshot")
    def jump_snapshot(self) -> None:
        self.jump("snapshots")

    @on(Button.Pressed, "#experiment-ask")
    def ask(self) -> None:
        if (selection := self.selection) is not None:
            self.post_message(AskAgent(selection))
