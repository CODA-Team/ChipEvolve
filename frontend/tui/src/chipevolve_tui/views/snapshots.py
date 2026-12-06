"""Data Foundation snapshot catalog and stored engineering facts."""

from __future__ import annotations

import asyncio
from functools import partial
from itertools import pairwise
from typing import cast

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Input, Static, TabbedContent, TabPane

from ..client import BffClient, BffError, JsonObject
from ..models import MISSING, format_metric, timing_point_delay


def _df_result(response: JsonObject | BaseException) -> tuple[JsonObject, str]:
    if isinstance(response, BffError):
        return {}, str(response)
    if isinstance(response, BaseException):
        raise response
    data = cast(JsonObject, response.get("data", response))
    status = response.get("status")
    if status in {None, "available"}:
        return data, ""
    missing = response.get("missing", [])
    detail = data.get("reason") or data.get("error")
    suffix = f" · missing {', '.join(missing)}" if missing else ""
    return data, f"DF {status}{suffix}" + (f" · {detail}" if detail else "")


class SnapshotsView(Vertical):
    def __init__(self, client: BffClient) -> None:
        super().__init__(id="snapshots")
        self.client = client
        self.snapshot_id: str | None = None
        self.path_id: str | None = None
        self._rows: list[JsonObject] = []
        self._snapshot: JsonObject = {}
        self._pinned = False

    def compose(self) -> ComposeResult:
        with Horizontal(classes="filters"):
            yield Input(
                placeholder="Design ID · Enter",
                classes="design-filter",
                id="snapshot-design",
            )
            yield Input(placeholder="Run ID · Enter", id="snapshot-run-filter")
        with Horizontal(id="snapshot-split"):
            with Vertical(id="snapshot-catalog"):
                yield DataTable(
                    id="snapshot-table", cursor_type="row", zebra_stripes=True
                )
                yield Static("", id="snapshot-catalog-note", classes="notice")
            with Vertical(id="snapshot-inspector"):
                yield Static("Select a snapshot", id="snapshot-summary")
                with TabbedContent(id="snapshot-tabs"):
                    with TabPane("Timing", id="snapshot-timing"):
                        yield DataTable(
                            id="timing-paths", cursor_type="row", zebra_stripes=True
                        )
                        yield Static("", id="timing-note", classes="notice")
                        yield DataTable(
                            id="timing-points", cursor_type="row", zebra_stripes=True
                        )
                        yield Static("", id="points-note", classes="notice")
                    with TabPane("Metrics", id="snapshot-metrics-pane"):
                        yield DataTable(
                            id="snapshot-metrics", cursor_type="row", zebra_stripes=True
                        )
                        yield Static("", id="metrics-note", classes="notice")
                    with TabPane("Routing", id="snapshot-routing-pane"):
                        yield Static("", id="snapshot-routing")

    def on_mount(self) -> None:
        for identifier, title, columns in (
            ("snapshot-table", "Snapshots", ("Snapshot", "Design", "Run", "Stage")),
            (
                "timing-paths",
                "Top timing paths",
                ("Slack (ns)", "Startpoint", "Endpoint", "Group", "Check"),
            ),
            (
                "timing-points",
                "Timing points",
                ("Pin/Object", "Arrival (ns)", "Slew (ns)", "Cap (fF)", "Delay (ns)"),
            ),
            (
                "snapshot-metrics",
                "Canonical metrics",
                ("Metric", "Value", "Unit", "Stage"),
            ),
        ):
            table = self.query_one(f"#{identifier}", DataTable)
            table.border_title = title
            table.add_columns(*columns)

    def _note(self, identifier: str, message: str) -> None:
        widget = self.query_one(f"#{identifier}", Static)
        widget.update(Text(message))
        widget.display = bool(message)

    def reset_catalog(self) -> None:
        self.select_snapshot(None)
        self._rows.clear()
        self.query_one("#snapshot-table", DataTable).clear()

    async def load_catalog(self, design: str | None, run_id: str | None) -> None:
        try:
            response = await self.client.snapshots(design_id=design, run_id=run_id)
        except BffError as error:
            self._note("snapshot-catalog-note", str(error))
            return
        data, note = _df_result(response)
        rows = data.get("snapshots", [])
        self._note(
            "snapshot-catalog-note",
            note
            or (
                ""
                if rows
                else "No matching snapshots. Clear a filter or inspect a result with imported facts."
            ),
        )
        if rows != self._rows:
            self._rows = rows
            self._render_catalog()
        if self.snapshot_id is None and rows:
            self.select_snapshot(rows[0]["snapshot_id"])

    def _render_catalog(self) -> None:
        table = self.query_one("#snapshot-table", DataTable)
        table.clear()
        rows = self._rows.copy()
        if (
            self._pinned
            and self._snapshot
            and not any(row["snapshot_id"] == self.snapshot_id for row in rows)
        ):
            rows.insert(0, self._snapshot)
        for index, item in enumerate(rows):
            key = item["snapshot_id"]
            table.add_row(
                Text(key),
                Text(item.get("design_id") or MISSING),
                Text(item.get("run_id") or MISSING),
                Text(item.get("stage") or MISSING),
                key=key,
            )
            if key == self.snapshot_id:
                table.move_cursor(row=index, scroll=False)

    @on(DataTable.RowSelected, "#snapshot-table")
    def select_row(self, event: DataTable.RowSelected) -> None:
        self.select_snapshot(event.row_key.value)

    def select_snapshot(self, snapshot_id: str | None, *, pinned: bool = False) -> None:
        self._pinned = pinned
        if self.snapshot_id == snapshot_id:
            return
        self.snapshot_id, self.path_id = snapshot_id, None
        self.workers.cancel_group(self, "points")
        self._snapshot = {}
        for identifier in ("timing-paths", "timing-points", "snapshot-metrics"):
            self.query_one(f"#{identifier}", DataTable).clear()
        for identifier in (
            "timing-note",
            "points-note",
            "metrics-note",
            "snapshot-routing",
        ):
            self._note(identifier, "")
        self._note(
            "snapshot-summary",
            f"Loading {snapshot_id}…" if snapshot_id else "Select a snapshot",
        )
        self.refresh_snapshot()

    def refresh_snapshot(self) -> None:
        if self.snapshot_id is not None:
            self.run_worker(
                partial(self._load_snapshot, self.snapshot_id),
                group="snapshot",
                exclusive=True,
            )
        else:
            self.workers.cancel_group(self, "snapshot")

    async def _load_snapshot(self, snapshot_id: str) -> None:
        summary, setup, hold, metrics, routing = await asyncio.gather(
            self.client.snapshot_summary(snapshot_id),
            self.client.snapshot_timing_paths(snapshot_id, check="setup"),
            self.client.snapshot_timing_paths(snapshot_id, check="hold"),
            self.client.snapshot_metrics(snapshot_id),
            self.client.snapshot_routing_totals(snapshot_id),
            return_exceptions=True,
        )
        if snapshot_id != self.snapshot_id:
            return
        data, note = _df_result(summary)
        self._snapshot = data.get("snapshot", {})
        self._render_catalog()
        scope = " · ".join(
            str(value)
            for value in (
                snapshot_id,
                self._snapshot.get("stage"),
                self._snapshot.get("run_id"),
                note,
            )
            if value
        )
        self._note("snapshot-summary", scope)
        self._show_paths(snapshot_id, setup, hold)
        self._show_metrics(metrics)
        self._show_routing(routing)

    def _show_paths(
        self, snapshot_id: str, *responses: JsonObject | BaseException
    ) -> None:
        table = self.query_one("#timing-paths", DataTable)
        table.clear()
        notes = []
        for check, response in zip(("setup", "hold"), responses, strict=True):
            data, note = _df_result(response)
            paths = data.get("timing_paths", [])
            for path in paths:
                table.add_row(
                    format_metric(path.get("slack_ns")),
                    Text(path.get("startpoint") or MISSING),
                    Text(path.get("endpoint") or MISSING),
                    Text(path.get("group") or MISSING),
                    Text(path.get("check") or check),
                    key=path["path_id"],
                )
            if note or not paths:
                notes.append(f"{check}: {note or 'no indexed paths'}")
        self._note("timing-note", " · ".join(notes))
        if self.path_id is not None:
            if self.path_id in (row.value for row in table.rows):
                self.run_worker(
                    partial(self._load_points, snapshot_id, self.path_id),
                    group="points",
                    exclusive=True,
                )
            else:
                self.path_id = None
                self.query_one("#timing-points", DataTable).clear()
                self._note("points-note", "Select a timing path.")

    def _show_metrics(self, response: JsonObject | BaseException) -> None:
        data, note = _df_result(response)
        table = self.query_one("#snapshot-metrics", DataTable)
        table.clear()
        metrics = data.get("metrics", [])
        for item in metrics:
            table.add_row(
                Text(item["name"]),
                format_metric(item.get("value")),
                Text(item.get("unit") or MISSING),
                Text(item.get("stage") or MISSING),
            )
        self._note("metrics-note", note or ("" if metrics else "No canonical metrics."))

    def _show_routing(self, response: JsonObject | BaseException) -> None:
        data, note = _df_result(response)
        if data.get("segment_count") is None:
            detail = f" · {note}" if note else ""
            self._note(
                "snapshot-routing",
                f"Routing totals unavailable for this snapshot{detail}",
            )
            return
        self._note(
            "snapshot-routing",
            f"Wire segments  {format_metric(data['segment_count'])}\n"
            f"Total length    {format_metric(data.get('wirelength_um'))} µm\n"
            f"Vias            {format_metric(data.get('via_count'))}\n"
            f"{note}",
        )

    @on(DataTable.RowSelected, "#timing-paths")
    def select_path(self, event: DataTable.RowSelected) -> None:
        if self.snapshot_id is not None and event.row_key.value is not None:
            self.path_id = event.row_key.value
            self.query_one("#timing-points", DataTable).clear()
            self._note("points-note", "Loading timing points…")
            self.run_worker(
                partial(self._load_points, self.snapshot_id, self.path_id),
                group="points",
                exclusive=True,
            )

    async def _load_points(self, snapshot_id: str, path_id: str) -> None:
        try:
            response = await self.client.snapshot_timing_path_points(
                snapshot_id, path_id
            )
        except BffError as error:
            response = error
        if (snapshot_id, path_id) != (self.snapshot_id, self.path_id):
            return
        data, note = _df_result(response)
        points = data.get("timing_points", [])
        table = self.query_one("#timing-points", DataTable)
        table.clear()
        for previous, point in pairwise([{}, *points]):
            table.add_row(
                Text(
                    point.get("pin_name")
                    or point.get("pin_id")
                    or point.get("object_id")
                    or MISSING
                ),
                *(
                    format_metric(point.get(field))
                    for field in ("arrival_ns", "slew_ns", "load_ff")
                ),
                format_metric(timing_point_delay(previous, point)),
            )
        self._note("points-note", note or ("" if points else "No timing points."))
