"""Run list and resumable SSE inspection."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from contextlib import aclosing
from functools import partial

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import (
    Button,
    DataTable,
    Input,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
    Tree,
)
from textual.worker import Worker

from ..client import TERMINAL_STATES, BffClient, BffError, JsonObject
from ..models import MISSING, RunRow


class RunsView(Vertical):
    def __init__(self, client: BffClient) -> None:
        super().__init__(id="runs")
        self.client = client
        self.run_id: str | None = None
        self.attempt_id: str | None = None
        self.paused = False
        self.page_offset = 0
        self._rows: list[RunRow] = []
        self._pinned = False
        self._worker: Worker[None] | None = None
        self._terminal = False
        self._run: JsonObject = {}
        self._tree_state: list[tuple[str, str, str, list[tuple[str, str]]]] = []
        self._event_ids: set[str] = set()
        self._last_event: str | None = None
        self._log_offsets: dict[str, int] = {}
        self._partial: dict[str, str] = {}
        self._lines: deque[tuple[str, str]] = deque(maxlen=2000)

    def compose(self) -> ComposeResult:
        with Horizontal(classes="filters"):
            yield Input(
                placeholder="Design ID · Enter",
                classes="design-filter",
                id="run-design",
            )
            yield Input(placeholder="Run status · Enter", id="run-status-filter")
            yield Button("Prev", id="runs-prev", disabled=True)
            yield Button("Next", id="runs-next", disabled=True)
        with Horizontal(id="run-split"):
            yield DataTable(id="run-table", cursor_type="row", zebra_stripes=True)
            with Vertical(id="run-inspector"):
                yield Static("Select a run", id="run-summary")
                with Horizontal(id="run-stream-split"):
                    yield Tree("All attempts", id="run-stages")
                    with TabbedContent(id="run-tabs"):
                        with TabPane("Logs", id="run-logs-pane"):
                            with Horizontal(classes="filters"):
                                yield Input(
                                    placeholder="Filter log lines", id="log-filter"
                                )
                                yield Button("Pause", id="pause-tail")
                            yield RichLog(id="run-logs", max_lines=2000, wrap=True)
                            yield Static("", id="log-fragment", classes="notice")
                        with TabPane("Timeline", id="run-timeline-pane"):
                            yield DataTable(
                                id="run-timeline", cursor_type="row", zebra_stripes=True
                            )
                yield Static("", id="stream-state", classes="notice")

    def on_mount(self) -> None:
        self.query_one("#run-table", DataTable).border_title = "Runs"
        self.query_one("#run-table", DataTable).add_columns(
            "Run", "Design", "Plugin", "Status", "Waiting for", "Task"
        )
        self.query_one("#run-timeline", DataTable).add_columns(
            "Occurred", "Event", "Producer", "Attempt", "Payload"
        )
        self.query_one("#run-stages", Tree).border_title = "Stages & attempts"

    def show_rows(self, rows: list[JsonObject]) -> None:
        updated = [RunRow.from_payload(row) for row in rows]
        if updated != self._rows:
            self._rows = updated
            self._render_rows()
        self.query_one("#runs-prev", Button).disabled = self.page_offset == 0
        self.query_one("#runs-next", Button).disabled = len(rows) < 100
        if self.run_id is None and self._rows:
            self.select_run(self._rows[0].run_id)
        elif self.run_id is None:
            self.query_one("#run-summary", Static).update(
                "No matching runs. Clear a filter or open a run from an experiment."
            )

    def _render_rows(self) -> None:
        table = self.query_one("#run-table", DataTable)
        cursor = table.cursor_row
        table.clear()
        rows = self._rows.copy()
        listed = next((row for row in rows if row.run_id == self.run_id), None)
        if self._run and (listed or self._pinned):
            run = RunRow.from_payload(
                {
                    **self._run,
                    "plugin_id": (
                        listed.plugin_id
                        if listed
                        else next(iter(self._run.get("stages", [])), {}).get(
                            "plugin_id"
                        )
                    ),
                }
            )
            if listed:
                rows[rows.index(listed)] = run
            else:
                rows.insert(0, run)
        for row in rows:
            cells = [Text(cell) for cell in row.cells()]
            if row.status == "succeeded":
                cells[3].stylize("#34d399")
            elif row.status in {"failed", "timed_out", "lost"}:
                cells[3].stylize("#fb7185")
            elif row.status in {"queued", "retry_wait", "preparing"}:
                cells[3].stylize("#fbbf24")
            table.add_row(*cells, key=row.run_id)
        if rows:
            index = next(
                (i for i, row in enumerate(rows) if row.run_id == self.run_id), None
            )
            table.move_cursor(row=cursor if index is None else index, scroll=False)

    @on(DataTable.RowSelected, "#run-table")
    def select_row(self, event: DataTable.RowSelected) -> None:
        self.select_run(event.row_key.value)

    def select_run(self, run_id: str | None, *, pinned: bool = False) -> None:
        self._pinned = pinned
        if self.run_id == run_id:
            self.start_tail()
            return
        self.stop_tail()
        self.run_id, self.attempt_id = run_id, None
        self._terminal = False
        self._run = {}
        self._tree_state = []
        self._event_ids.clear()
        self._last_event = None
        self._log_offsets.clear()
        self._partial.clear()
        self._lines.clear()
        self.query_one("#run-logs", RichLog).clear()
        self._show_fragment()
        self.query_one("#run-timeline", DataTable).clear()
        tree = self.query_one("#run-stages", Tree)
        tree.clear()
        tree.root.expand()
        self.query_one("#run-summary", Static).update(Text(run_id or "Select a run"))
        self._stream_state("")
        if run_id is not None:
            self.start_tail()

    def start_tail(self, *, manual: bool = False) -> None:
        if self.run_id is not None and (
            manual
            or not self._terminal
            and (self._worker is None or self._worker.is_finished)
        ):
            self._worker = self.run_worker(
                partial(self._follow, self.run_id, manual=manual),
                group="tail",
                exclusive=True,
            )

    def stop_tail(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self._worker = None

    def _stream_state(self, message: str, *, warning: bool = False) -> None:
        state = self.query_one("#stream-state", Static)
        state.update(Text(message, style="#fbbf24" if warning else "#94a3b8"))
        state.display = bool(message)

    async def _follow(self, run_id: str, *, manual: bool) -> None:
        delay = 0.5
        if manual:
            try:
                await self._read_history(run_id)
                if self._terminal:
                    return
            except BffError as error:
                self._stream_state(str(error), warning=True)
        while True:
            try:
                self._stream_state("Connecting to run events…")
                if await self._consume_events(run_id) == "terminal":
                    self._finish()
                    return
                delay = 0.5
                self._stream_state("Reconnecting to run events…")
            except BffError as error:
                if error.status in {400, 401, 403, 404}:
                    self._stream_state(f"{error} · r to refresh", warning=True)
                    return
                self._stream_state(f"{error} · retrying · r to refresh", warning=True)
                delay = min(delay * 2, 8)
            await asyncio.sleep(delay)

    async def _consume_events(self, run_id: str) -> str:
        async with aclosing(self.client.stream_run_events(run_id)) as events:
            async for name, data in events:
                if name == "status":
                    self._show_run(data["run"])
                    self._stream_state("Live")
                elif name == "timeline":
                    self._add_events(data["timeline"])
                elif name == "log":
                    await self._accept_log(run_id, data["logs"])
                elif name == "done":
                    reason = data["reason"]
                    if reason == "upstream_error":
                        status = data["http_status"]
                        raise BffError(
                            f"Upstream stream error · HTTP {status}", status=status
                        )
                    return reason
        raise BffError("Run event stream disconnected")

    async def _read_history(self, run_id: str) -> None:
        run = (await self.client.run_detail(run_id))["run"]
        self._show_run(run)
        while True:
            events = (
                await self.client.run_timeline(run_id, after_event_id=self._last_event)
            )["timeline"]
            self._add_events(events)
            if len(events) < 100:
                break
        for stage in run.get("stages", []):
            for attempt in stage["attempts"]:
                attempt_id = attempt["attempt_id"]
                while True:
                    page = (
                        await self.client.run_logs(
                            run_id,
                            attempt_id=attempt_id,
                            offset=self._log_offsets.get(attempt_id, 0),
                        )
                    )["logs"]
                    await self._accept_log(run_id, page)
                    if not page["truncated"]:
                        break
        if run["status"] in TERMINAL_STATES:
            self._finish()

    def _finish(self) -> None:
        self._terminal = True
        for attempt, line in self._partial.items():
            if line:
                self._append_line(attempt, line)
        self._partial.clear()
        if not self.paused:
            self._show_fragment()
        self._stream_state("Run complete")

    def _show_run(self, run: JsonObject) -> None:
        if run == self._run:
            return
        self._run = run
        self._render_rows()
        wait = f" · {run['waiting_for']}" if run.get("waiting_for") else ""
        self.query_one("#run-summary", Static).update(
            Text(f"{run['run_id']} · {run['status']}{wait}")
        )
        stages = [
            (
                stage["stage_run_id"],
                stage["stage_key"],
                stage["status"],
                [
                    (attempt["attempt_id"], attempt["status"])
                    for attempt in stage["attempts"]
                ],
            )
            for stage in run.get("stages", [])
        ]
        if stages == self._tree_state:
            return
        self._tree_state = stages
        tree = self.query_one("#run-stages", Tree)
        expanded = {node.data for node in tree.root.children if node.is_expanded}
        had_stages = bool(tree.root.children)
        tree.clear()
        tree.root.expand()
        for stage_id, key, status, attempts in stages:
            node = tree.root.add(
                Text(f"{key} · {status}"),
                data=stage_id,
                expand=not had_stages or stage_id in expanded,
            )
            for attempt_id, attempt_status in attempts:
                leaf = node.add_leaf(
                    Text(f"{attempt_id} · {attempt_status}"), data=attempt_id
                )
                if attempt_id == self.attempt_id:
                    node.expand()
                    tree.move_cursor(leaf)

    def _add_events(self, events: list[JsonObject]) -> None:
        table = self.query_one("#run-timeline", DataTable)
        for event in events:
            event_id = event["event_id"]
            if event_id in self._event_ids:
                continue
            self._event_ids.add(event_id)
            self._last_event = event_id
            payload = json.dumps(
                event.get("payload"), ensure_ascii=False, separators=(", ", ": ")
            )
            if len(payload) > 180:
                payload = payload[:179] + "…"
            table.add_row(
                Text(event["occurred_at"]),
                Text(event["event_type"]),
                Text(event["producer"]),
                Text(event.get("attempt_id") or MISSING),
                Text(payload),
                key=event_id,
            )

    async def _accept_log(self, run_id: str, log: JsonObject) -> None:
        attempt = log["attempt_id"]
        previous = self._log_offsets.get(attempt, 0)
        if log["next_offset"] <= previous:
            return
        if log["offset"] < previous:
            # A replay can end mid-page. Fetch the missing bytes at the EF cursor
            # because decoded content cannot be sliced reliably by byte offset.
            log = (
                await self.client.run_logs(run_id, attempt_id=attempt, offset=previous)
            )["logs"]
        self._log_offsets[attempt] = log["next_offset"]
        lines = (self._partial.pop(attempt, "") + log["content"]).split("\n")
        self._partial[attempt] = lines.pop()[-65536:]
        for line in lines:
            self._append_line(attempt, line.removesuffix("\r"))
        if not self.paused:
            self._show_fragment()

    def _append_line(self, attempt: str, line: str) -> None:
        self._lines.append((attempt, line))
        if not self.paused:
            self._write_line(attempt, line)

    def _write_line(self, attempt: str, line: str) -> None:
        if (text := self._filter_line(attempt, line)) is not None:
            self.query_one("#run-logs", RichLog).write(text)

    def _filter_line(self, attempt: str, line: str) -> Text | None:
        term = self.query_one("#log-filter", Input).value.casefold()
        if (
            self.attempt_id is None or attempt == self.attempt_id
        ) and term in line.casefold():
            text = (
                Text(f"[{attempt}] ", style="#94a3b8")
                if self.attempt_id is None
                else Text()
            )
            text.append(line)
            return text
        return None

    def _show_fragment(self) -> None:
        text = None
        for attempt in reversed(self._partial):
            if self._partial[attempt]:
                text = self._filter_line(attempt, self._partial[attempt])
                if text is not None:
                    break
        fragment = self.query_one("#log-fragment", Static)
        fragment.update(text or "")
        fragment.display = bool(text)

    @on(Tree.NodeSelected, "#run-stages")
    def select_attempt(self, event: Tree.NodeSelected) -> None:
        if event.node is event.node.tree.root or not event.node.allow_expand:
            self.attempt_id = event.node.data
            self.query_one("#run-tabs", TabbedContent).active = "run-logs-pane"
            self.filter_logs()

    @on(Input.Changed, "#log-filter")
    def filter_logs(self) -> None:
        self.query_one("#run-logs", RichLog).clear()
        for attempt, line in self._lines:
            self._write_line(attempt, line)
        self._show_fragment()

    @on(Button.Pressed, "#pause-tail")
    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self.query_one("#pause-tail", Button).label = (
            "Resume" if self.paused else "Pause"
        )
        if not self.paused:
            self.filter_logs()
