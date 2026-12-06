import asyncio
import json
from pathlib import Path

import httpx
import pytest
from chipevolve_tui import __main__ as cli
from chipevolve_tui.actions import LocalActionRunner
from chipevolve_tui.app import ChipEvolveApp
from chipevolve_tui.client import BffClient
from chipevolve_tui.embedded_bff import EmbeddedBff, _find_bff, _load_bff
from chipevolve_tui.widgets.controls_modal import ControlsModal
from chipevolve_tui.widgets.help_modal import HelpModal
from chipevolve_tui.widgets.status_bar import StatusBar
from rich.text import Text
from textual.widgets import (
    Button,
    DataTable,
    Input,
    RichLog,
    Select,
    Static,
    TabbedContent,
    Tree,
)

_DESIGN = {
    "design_id": "ibex",
    "nickname": "ib",
    "top": "ibex_top",
    "platform": "asap7",
    "clock_period_ns": 2.5,
}
_RUN = {
    "run_id": "run-1",
    "design_id": "ibex",
    "plugin_id": "flow",
    "status": "running",
    "task_id": "task-1",
}
_SNAPSHOT = {
    "snapshot_id": "snap/sta",
    "run_id": "run-1",
    "design_id": "ibex",
    "stage": "finish",
}
_EVENT = {
    "event_id": "event-1",
    "event_type": "attempt.started",
    "occurred_at": "2026-12-06T04:00:00Z",
    "producer": "worker",
    "stage_run_id": "stage-1",
    "attempt_id": "a-1",
    "payload": {"worker": "local"},
}


def experiment(key, slack, *, pending=False):
    return {
        "design_id": "ibex",
        "key": key,
        "capability": "flow",
        "has_result": True,
        "updated_at": "2026-12-06T04:00:00Z",
        "status": {"status": "pending" if pending else "succeeded"},
        "lifecycle": [
            {
                "status": "waiting",
                "waiting_for": "worker claim",
                "receipt": "jobs/x/lifecycle.json",
            }
        ]
        if pending
        else [],
        "result": {
            "metrics": {
                "finish__timing__setup__ws": slack,
                "finish__timing__setup__tns": -0.5,
                "finish__power__total": 0.2,
                "finish__design__instance__area": 120,
            },
            "route_drc": 0,
            "final_feasible": not pending,
            "run_id": "run-1",
            "objective_id": "obj-1",
            "condition_id": "condition-1",
            "candidate_count": 2,
            "delivery_state": "delivered",
            "execution_state": "succeeded",
            "snapshot_ids": {"orfs": "snap-metrics", "opensta": "snap/sta"},
        },
    }


def run_detail(status="running"):
    return {
        **{key: val for key, val in _RUN.items() if key != "plugin_id"},
        "status": status,
        "waiting_for": None,
        "stages": [
            {
                "stage_run_id": "stage-1",
                "stage_key": "finish",
                "plugin_id": "flow",
                "status": status,
                "attempts": [
                    {"attempt_id": "a-1", "status": status},
                    {"attempt_id": "a-2", "status": status},
                ],
            }
        ],
    }


def log_page(attempt, content, offset=0):
    return {
        "run": "run-1",
        "attempt_id": attempt,
        "content": content,
        "offset": offset,
        "next_offset": offset + len(content.encode()),
        "truncated": False,
        "max_bytes": 65536,
    }


def event(name, payload):
    return f"event: {name}\ndata: {json.dumps(payload)}\n\n"


def stream(*events):
    return httpx.Response(
        200, text="".join(events), headers={"Content-Type": "text/event-stream"}
    )


class Backend:
    def __init__(self):
        self.requests = []
        self.errors = {}
        self.experiments = [
            experiment("baseline", -0.25),
            experiment("candidate", -0.125, pending=True),
        ]
        self.event_streams = []
        self.routing_missing = False

    def __call__(self, request):
        self.requests.append(request.url)
        path = request.url.path
        if path in self.errors:
            return httpx.Response(502, json={"error": "upstream_unavailable"})
        if path == "/api/health":
            return httpx.Response(
                200,
                json={
                    "service": "chipevolve-frontend-bff",
                    "status": "degraded" if self.errors else "ok",
                    "kernel": {
                        "status": "ok",
                        "workers": [{"worker_id": "local", "state": "running"}],
                        "capacity": {
                            "cpu_cores": 32,
                            "budget_cpu_cores": 16,
                            "memory_bytes": 64 * 1024**3,
                            "budget_memory_bytes": 32 * 1024**3,
                        },
                        "queue": {"waiting": 2},
                    },
                    "data": {"status": "unavailable", "http_status": 502}
                    if self.errors
                    else {
                        "status": "ok",
                        "database": {
                            "path": "/df/store.sqlite",
                            "snapshots": 2,
                            "manifest_sha256": "abc123",
                        },
                    },
                    "designs": [_DESIGN],
                },
            )
        if path == "/api/designs":
            return httpx.Response(200, json={"designs": [_DESIGN], "catalog": None})
        if path == "/api/experiments":
            assert request.url.params["include_summary"] == "1"
            return httpx.Response(200, json={"experiments": self.experiments})
        if path.startswith("/api/experiments/ibex/"):
            row = next(
                row for row in self.experiments if row["key"] == path.rsplit("/", 1)[1]
            )
            return httpx.Response(
                200,
                json={
                    **row,
                    "request": {
                        "capability": row["capability"],
                        "strategy": {"seed": 7},
                        "rounds": 3,
                        "candidates": 4,
                        "seconds": 900,
                    },
                    "branch_outcomes": [
                        {"status": "delivered", "candidate_id": "flow-1"},
                        {
                            "status": "rejected",
                            "candidate_id": "flow-2",
                            "error_type": "ValueError",
                            "detail": "wrong objective",
                        },
                    ],
                },
            )
        if path == "/api/runs":
            return httpx.Response(
                200,
                json={
                    "runs": [
                        row
                        for row in [_RUN]
                        if request.url.params.get("status", row["status"])
                        == row["status"]
                    ]
                },
            )
        if path == "/api/runs/run-1":
            return httpx.Response(200, json={"run": run_detail("succeeded")})
        if path == "/api/runs/run-1/timeline":
            assert request.url.params.get("after_event_id") in {None, "event-1"}
            return httpx.Response(
                200,
                json={
                    "timeline": []
                    if request.url.params.get("after_event_id")
                    else [_EVENT]
                },
            )
        if path == "/api/runs/run-1/logs":
            attempt = request.url.params["attempt_id"]
            offset = int(request.url.params["offset"])
            content = (
                "placement complete\n" if attempt == "a-1" else "routing complete\n"
            ).encode()
            return httpx.Response(
                200, json={"logs": log_page(attempt, content[offset:].decode(), offset)}
            )
        if path == "/api/runs/run-1/events":
            if self.event_streams:
                return self.event_streams.pop(0)
            return stream(
                event("status", {"run": run_detail()}),
                event("timeline", {"timeline": [_EVENT]}),
                event("log", {"logs": log_page("a-1", "placement complete\n")}),
                event("log", {"logs": log_page("a-2", "routing complete\n")}),
                event("status", {"run": run_detail("succeeded")}),
                event("done", {"reason": "terminal", "status": "succeeded"}),
            )
        if path == "/api/snapshots":
            return self.df(
                {"snapshots": [_SNAPSHOT, {**_SNAPSHOT, "snapshot_id": "snap-metrics"}]}
            )
        if path.startswith(
            ("/api/snapshots/snap/sta/", "/api/snapshots/snap-metrics/")
        ):
            assert request.url.raw_path.startswith(
                (b"/api/snapshots/snap%2Fsta/", b"/api/snapshots/snap-metrics/")
            )
            if path.endswith("/summary"):
                return self.df(
                    {"snapshot": _SNAPSHOT, "run_summary": {"dbu_per_micron": 2000}}
                )
            if path.endswith("/metrics"):
                return self.df(
                    {
                        "metrics": [
                            {
                                "name": "setup_wns",
                                "value": -0.12,
                                "unit": "ns",
                                "stage": "finish",
                            }
                        ]
                    }
                )
            if path.endswith("/timing-paths"):
                check = request.url.params["check"]
                return self.df(
                    {
                        "timing_paths": [
                            {
                                "path_id": f"{check}/1",
                                "startpoint": "u1/Q",
                                "endpoint": "u2/D",
                                "slack": -1e-10,
                                "slack_ns": -0.1,
                                "group": "clk",
                                "check": check,
                            }
                        ]
                    }
                )
            if path.endswith("/timing-paths/setup/1/points"):
                assert b"setup%2F1" in request.url.raw_path
                return self.df(
                    {
                        "timing_points": [
                            {
                                "point_id": "point-1",
                                "pin_name": "u1/Q",
                                "path_section": "source_path",
                                "ordinal": 0,
                                "arrival_ns": 0.2,
                                "slew_ns": 0.03,
                                "load_ff": 1.8,
                            },
                            {
                                "point_id": "point-2",
                                "pin_name": "u2/D",
                                "path_section": "source_path",
                                "ordinal": 1,
                                "arrival_ns": 0.35,
                                "slew_ns": 0.04,
                            },
                        ]
                    },
                    status="partial",
                    missing=["timing_points.load"],
                )
            if path.endswith("/routing-totals"):
                if self.routing_missing:
                    return self.df(
                        {"reason": "geometry not imported"},
                        status="unavailable",
                        missing=["physical_context"],
                    )
                return self.df(
                    {"segment_count": 391, "wirelength_um": 1931.5, "via_count": 108}
                )
        raise AssertionError(f"Unexpected GET {request.url}")

    @staticmethod
    def df(data, *, status="available", missing=()):
        return httpx.Response(
            200, json={"status": status, "missing": list(missing), "data": data}
        )

    def app(self, **kwargs):
        return ChipEvolveApp(
            BffClient("http://local", transport=httpx.MockTransport(self)),
            poll_seconds=60,
            **kwargs,
        )


def label(app, selector):
    content = app.query_one(selector, Static).renderable
    return content.plain if isinstance(content, Text) else str(content)


def cells(table, row):
    return [
        cell.plain if isinstance(cell, Text) else cell for cell in table.get_row_at(row)
    ]


def log_text(app):
    return "\n".join(line.text for line in app.query_one("#run-logs", RichLog).lines)


async def test_overview_mount_navigation_filters_and_baseline():
    backend = Backend()
    app = backend.app(design="ibex")
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.pause()
        assert "EF ok · W 1/1" in label(app, StatusBar)
        assert "Q 2" in label(app, StatusBar)
        assert "DF ok" in label(app, StatusBar)
        assert "ibex" in label(app, StatusBar)
        assert "Alerts 1" in label(app, StatusBar)
        assert "Capacity 32 cores" in label(app, "#ef-health")
        assert "/df/store.sqlite" in label(app, "#df-health")
        assert "2 snapshots" in label(app, "#df-health")
        assert cells(app.query_one("#overview-designs", DataTable), 0)[:3] == [
            "ibex",
            "ib",
            "ibex_top",
        ]
        assert (
            cells(app.query_one("#overview-alerts", DataTable), 0)[1]
            == "ibex/candidate"
        )

        await pilot.press("2")
        await pilot.pause()
        table = app.query_one("#qor-table", DataTable)
        assert cells(table, 0)[4:8] == ["-0.25", "-0.5", "—", "—"]
        await pilot.press("b")
        await pilot.pause()
        assert sum(col.label.plain == "Δ" for col in table.ordered_columns) == 7
        assert "★ baseline" in cells(table, 0)
        assert cells(table, 1)[4:6] == ["-0.125", "+0.125"]
        assert table.get_row_at(1)[5].style == "#34d399"
        assert "1 delivered / 1 rejected" in label(app, "#experiment-detail")
        assert "wrong objective" in label(app, "#experiment-detail")
        assert "overrides" in label(app, "#experiment-detail")
        assert "condition-1" in label(app, "#experiment-detail")
        await pilot.press("b")
        assert all(col.label.plain != "Δ" for col in table.ordered_columns)
        await pilot.press("/")
        assert app.focused.id == "experiment-filter"
        app.query_one("#experiment-filter", Input).value = "candidate"
        await pilot.pause()
        assert table.row_count == 1
        assert "worker claim" in label(app, "#experiment-detail")
        for key, name in (("3", "runs"), ("5", "snapshots"), ("1", "overview")):
            app.set_focus(None)
            await pilot.press(key)
            await pilot.pause()
            assert app.active_view == name
        assert any(url.params.get("design") == "ibex" for url in backend.requests)


async def test_jumps_open_exact_run_and_chosen_snapshot():
    backend = Backend()
    app = backend.app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("2")
        await pilot.pause()
        await pilot.press("g")
        await pilot.pause()
        assert app.active_view == "runs"
        assert app.runs_view.run_id == "run-1"
        assert cells(app.query_one("#run-table", DataTable), 0)[3] == "succeeded"
        await pilot.press("2")
        await pilot.pause()
        selector = app.query_one("#experiment-snapshot-id", Select)
        assert selector.value == "snap/sta"
        selector.value = "snap-metrics"
        await pilot.press("s")
        await pilot.pause()
        assert app.active_view == "snapshots"
        assert app.snapshots_view.snapshot_id == "snap-metrics"
        assert any(
            url.path == "/api/snapshots/snap-metrics/summary"
            for url in backend.requests
        )


async def test_runs_live_events_tree_attempt_selection_filters_and_terminal_stop():
    backend = Backend()
    app = backend.app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("3")
        await pilot.pause()
        tree = app.query_one("#run-stages", Tree)
        stage = tree.root.children[0]
        assert stage.label.plain == "finish · succeeded"
        assert [node.data for node in stage.children] == ["a-1", "a-2"]
        timeline = app.query_one("#run-timeline", DataTable)
        assert cells(timeline, 0)[1:4] == ["attempt.started", "worker", "a-1"]
        assert '"worker": "local"' in cells(timeline, 0)[4]
        assert "placement complete" in log_text(app)
        assert "routing complete" in log_text(app)
        tree.select_node(stage.children[1])
        await pilot.pause()
        assert app.runs_view.attempt_id == "a-2"
        assert "routing complete" in log_text(app)
        assert "placement complete" not in log_text(app)
        await pilot.press("p")
        assert app.runs_view.paused
        await pilot.press("p")
        assert not app.runs_view.paused
        app.query_one("#log-filter", Input).value = "placement"
        await pilot.pause()
        assert not log_text(app)
        assert label(app, "#stream-state") == "Run complete"
        assert sum(url.path.endswith("/events") for url in backend.requests) == 1


class DelayedEvents(httpx.AsyncByteStream):
    def __init__(self):
        self.release = asyncio.Event()
        self.closed = False

    async def __aiter__(self):
        yield event("status", {"run": run_detail()}).encode()
        yield event("log", {"logs": log_page("a-1", "first line\n")}).encode()
        await self.release.wait()
        yield event("log", {"logs": log_page("a-1", "second line\n", 11)}).encode()
        yield event("done", {"reason": "terminal", "status": "succeeded"}).encode()

    async def aclose(self):
        self.closed = True


async def test_pause_freezes_live_display_and_resume_drains_buffer():
    backend = Backend()
    events = DelayedEvents()
    backend.event_streams.append(httpx.Response(200, stream=events))
    app = backend.app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("3")
        await pilot.pause()
        assert "first line" in log_text(app)
        await pilot.press("p")
        events.release.set()
        await pilot.pause()
        assert "second line" not in log_text(app)
        assert label(app, "#stream-state") == "Run complete"
        await pilot.press("p")
        await pilot.pause()
        assert "second line" in log_text(app)
    assert events.closed


async def test_leaving_runs_closes_the_active_stream():
    backend = Backend()
    events = DelayedEvents()
    backend.event_streams.append(httpx.Response(200, stream=events))
    app = backend.app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("3")
        await pilot.pause()
        assert "first line" in log_text(app)
        await pilot.press("1")
        await pilot.pause()
        assert events.closed
        assert app.active_view == "overview"


async def test_runs_timeout_reconnect_deduplicates_replayed_timeline_and_logs():
    backend = Backend()
    backend.event_streams = [
        stream(
            event("status", {"run": run_detail()}),
            event("timeline", {"timeline": [_EVENT]}),
            event("log", {"logs": log_page("a-1", "placement ")}),
            event("done", {"reason": "timeout", "status": "running"}),
        ),
        stream(
            event("status", {"run": run_detail("succeeded")}),
            event("timeline", {"timeline": [_EVENT]}),
            event("log", {"logs": log_page("a-1", "placement complete\n")}),
            event("done", {"reason": "terminal", "status": "succeeded"}),
        ),
    ]
    app = backend.app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("3")
        async with asyncio.timeout(2):
            while label(app, "#stream-state") != "Run complete":
                await pilot.pause(0.05)
        assert log_text(app).count("placement complete") == 1
        assert app.query_one("#run-timeline", DataTable).row_count == 1
        assert any(
            url.path.endswith("/logs") and url.params["offset"] == "10"
            for url in backend.requests
        )


async def test_snapshots_ranked_paths_points_metrics_routes_and_filters():
    backend = Backend()
    app = backend.app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("5")
        await pilot.pause()
        catalog = app.query_one("#snapshot-table", DataTable)
        assert cells(catalog, 0) == ["snap/sta", "ibex", "run-1", "finish"]
        paths = app.query_one("#timing-paths", DataTable)
        assert cells(paths, 0) == ["-0.1", "u1/Q", "u2/D", "clk", "setup"]
        assert cells(paths, 1)[-1] == "hold"
        paths.focus()
        await pilot.press("enter")
        await pilot.pause()
        assert cells(app.query_one("#timing-points", DataTable), 0) == [
            "u1/Q",
            "0.2",
            "0.03",
            "1.8",
            "—",
        ]
        assert cells(app.query_one("#timing-points", DataTable), 1) == [
            "u2/D",
            "0.35",
            "0.04",
            "—",
            "0.15",
        ]
        assert "DF partial · missing timing_points.load" in label(app, "#points-note")
        tabs = app.query_one("#snapshot-tabs", TabbedContent)
        tabs.active = "snapshot-metrics-pane"
        await pilot.pause()
        assert cells(app.query_one("#snapshot-metrics", DataTable), 0) == [
            "setup_wns",
            "-0.12",
            "ns",
            "finish",
        ]
        tabs.active = "snapshot-routing-pane"
        await pilot.pause()
        assert "Wire segments  391" in label(app, "#snapshot-routing")
        assert "Vias            108" in label(app, "#snapshot-routing")
        filter_run = app.query_one("#snapshot-run-filter", Input)
        filter_run.value = "run-1"
        filter_run.focus()
        await pilot.press("enter")
        await pilot.pause()
        assert any(
            url.path == "/api/snapshots" and url.params.get("run_id") == "run-1"
            for url in backend.requests
        )


async def test_502s_degraded_health_manual_run_fallback_and_missing_routing():
    backend = Backend()
    backend.errors["/api/runs"] = True
    backend.routing_missing = True
    app = backend.app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.pause()
        assert "DF unavailable" in label(app, StatusBar)
        assert "502" in label(app, "#api-notice")
        assert app.query_one("#overview-designs", DataTable).row_count == 1
        await pilot.press("5")
        await pilot.pause()
        assert "Routing totals unavailable" in label(app, "#snapshot-routing")
        assert "missing physical_context" in label(app, "#snapshot-routing")
        del backend.errors["/api/runs"]
        backend.errors["/api/runs/run-1/events"] = True
        await pilot.press("3")
        await pilot.pause()
        assert "502" in label(app, "#stream-state")
        await pilot.press("r")
        await pilot.pause()
        assert app.query_one("#run-timeline", DataTable).row_count == 1
        assert "routing complete" in log_text(app)
        assert label(app, "#stream-state") == "Run complete"


def test_embedded_loader_and_lifecycle_without_socket(tmp_path):
    assert _load_bff(_find_bff()).create_server.__name__ == "create_server"
    script = tmp_path / "frontend_api.py"
    script.write_text(
        "from threading import Event\n"
        "from pathlib import Path\n"
        "class Server:\n"
        "    server_port = 43211\n"
        "    finished = Event()\n"
        "    def serve_forever(self, poll_interval):\n"
        "        self.finished.wait()\n"
        "    def shutdown(self):\n"
        "        self.finished.set()\n"
        "    def server_close(self):\n"
        "        self.config.write_text('closed')\n"
        "def create_server(path, *, host, port, token):\n"
        "    assert host == '127.0.0.1' and port == 0 and len(token) > 32\n"
        "    server = Server()\n"
        "    server.config = Path(path)\n"
        "    return server\n"
    )
    config = tmp_path / "config.json"
    with EmbeddedBff(config, bff_script=script) as bff:
        assert bff.base_url == "http://127.0.0.1:43211"
        assert len(bff.token) > 32
    assert config.read_text() == "closed"
    assert not (tmp_path / "__pycache__").exists()


async def test_real_embedded_bff_socket(tmp_path):
    state = tmp_path / "state"
    experiment_dir = state / "experiments" / "ibex" / "baseline"
    experiment_dir.mkdir(parents=True)
    (experiment_dir / "request.json").write_text('{"capability":"flow"}')
    config = tmp_path / "deployment.json"
    config.write_text(
        json.dumps(
            {
                "schema_version": "chip-evolve.local.v1",
                "state_root": str(state),
                "kernel_url": "http://127.0.0.1:1",
                "data_url": "http://127.0.0.1:1",
                "designs": {"ibex": {}},
            }
        )
    )
    try:
        with EmbeddedBff(config) as server:
            async with BffClient(server.base_url, token=server.token) as client:
                assert (await client.experiments("ibex"))["experiments"][0][
                    "key"
                ] == "baseline"
            async with httpx.AsyncClient(trust_env=False) as client:
                assert (
                    await client.get(server.base_url + "/api/experiments")
                ).status_code == 401
    except PermissionError:
        pytest.skip("Loopback sockets are restricted in this sandbox")


def test_cli_args_and_dispatch(monkeypatch):
    captured = []
    monkeypatch.setattr(
        cli,
        "_run",
        lambda args, base_url, token: captured.append((args, base_url, token)),
    )
    cli.main(
        ["--bff-url", "http://127.0.0.1:18930", "--token", "secret", "--design", "ibex"]
    )
    args, url, token = captured[0]
    assert (url, token, args.design, args.poll_seconds) == (
        "http://127.0.0.1:18930",
        "secret",
        "ibex",
        5.0,
    )
    args = cli.parse_args(["--config", "local.json", "--poll-seconds", "1.5"])
    assert (args.config, args.poll_seconds) == (Path("local.json"), 1.5)


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--config", "a", "--bff-url", "http://local"],
        ["--config", "a", "--token", "t"],
        ["--bff-url", "localhost:123"],
        ["--bff-url", "http://local", "--poll-seconds", "nan"],
        ["--config", "a", "--poll-seconds", "0"],
    ],
)
def test_cli_rejects_invalid_combinations(argv):
    with pytest.raises(SystemExit) as exc:
        cli.parse_args(argv)
    assert exc.value.code == 2


def transcript(app):
    return "\n".join(
        line.text
        for line in app.workspace.query_one("#agent-transcript", RichLog).lines
    )


async def enter_agent_text(app, pilot, text):
    field = app.query_one("#agent-input", Input)
    field.value = text
    field.focus()
    await pilot.press("enter")
    await pilot.pause()


async def test_home_cards_breadcrumb_keys_and_escape_focus():
    app = Backend().app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.pause()
        assert "Home" == label(app, "#breadcrumb")
        assert "READ-ONLY" in label(app, "#agent-target")
        assert "[SYSTEM]" in transcript(app)
        assert "2" in str(app.query_one("#launch-experiments", Button).label)
        assert (
            app.query_one("#agent-console").region.x
            > app.query_one("#home-overview").region.x
        )
        for key, view, title in [
            ("2", "experiments", "Experiments"),
            ("3", "runs", "Execution"),
            ("4", "agents", "Agents"),
            ("5", "snapshots", "Data"),
        ]:
            assert await pilot.click(f"#launch-{view}")
            assert app.active_view == view
            assert label(app, "#breadcrumb") == f"Home  ›  {title}"
            await pilot.press("escape")
            assert app.active_view == "overview"
            await pilot.press(key)
            assert app.active_view == view
            await pilot.press("escape")
            assert app.active_view == "overview"

        await pilot.press("2", "/")
        await pilot.pause()
        assert app.focused.id == "experiment-filter"
        await pilot.press("escape")
        assert app.active_view == "experiments"
        assert app.focused.id == "qor-table"
        await pilot.press("escape")
        assert app.active_view == "overview"


async def test_agent_console_status_target_question_citations_and_clear(
    local_deployment,
):
    config, _, root = local_deployment
    calls = []

    async def execute(command):
        calls.append(command)
        return (
            0,
            '{"summary":"Setup slipped in routing.","citations":["df://timing/setup/1"]}',
            "",
        )

    runner = LocalActionRunner(config, repo_root=root, command_executor=execute)
    backend = Backend()
    app = backend.app(action_runner=runner)
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.pause()
        assert "LOCAL ACTIVE" in label(app, "#agent-target")
        await enter_agent_text(app, pilot, "/status")
        assert "[YOU] /status" in transcript(app)
        assert "EF ok · DF ok" in transcript(app)
        assert "1 active/pending of 2 experiments" in transcript(app)
        await enter_agent_text(app, pilot, "What happened without a target?")
        assert "Choose a completed experiment" in transcript(app)
        assert not calls
        await enter_agent_text(app, pilot, "/target ibex/baseline")
        assert "Target: ibex/baseline" in label(app, "#agent-target")
        await enter_agent_text(app, pilot, "Why did setup slip?")
        assert "[YOU] Why did setup slip?" in transcript(app)
        assert "[AGENT] Setup slipped in routing." in transcript(app)
        assert "df://timing/setup/1" in transcript(app)
        assert calls[0][4] == "diagnose"
        assert calls[0][-2:] == ["--question", "Why did setup slip?"]
        await enter_agent_text(app, pilot, "/help")
        assert "/target design/key" in transcript(app)
        await enter_agent_text(app, pilot, "/clear")
        assert not transcript(app)


async def test_experiment_c_opens_home_with_experiment_and_pinned_reference():
    app = Backend().app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("2")
        await pilot.pause()
        await pilot.press("b", "down")
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        assert app.active_view == "overview"
        assert app.focused.id == "agent-input"
        assert "Target: ibex/candidate vs baseline" in label(app, "#agent-target")


async def test_specialist_workbench_groups_query_and_flow_and_inspects_receipts():
    backend = Backend()
    backend.experiments.append(
        {**experiment("investigation", 0), "capability": "diagnose"}
    )
    app = backend.app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("4")
        await pilot.pause()
        roster = app.query_one("#agent-roster", DataTable)
        assert roster.row_count == 6
        assert cells(roster, 0)[0] == "Query / Diagnose"
        assert cells(roster, 0)[2:6] == [1, 0, 1, 0]
        assert cells(roster, 1)[2:6] == [2, 1, 1, 0]
        await pilot.press("down")
        await pilot.pause()
        history = app.query_one("#agent-experiments", DataTable)
        assert history.row_count == 2
        assert cells(history, 0)[3] == "seed=7"
        history.focus()
        await pilot.press("down")
        await pilot.pause()
        inspector = label(app, "#agent-detail")
        for text in (
            "Strategy and budget",
            '"rounds": 3',
            '"candidates": 4',
            '"seconds": 900',
            "worker claim",
            "1 delivered / 1 rejected",
            "wrong objective",
            "condition-1",
        ):
            assert text in inspector
        await pilot.press("c")
        await pilot.pause()
        assert app.active_view == "overview"
        assert "ibex/candidate" in label(app, "#agent-target")


async def test_controls_preview_confirm_cancel_resume_and_dispatch_pending(
    local_deployment,
):
    config, _, root = local_deployment
    requests, commands = [], []

    def respond(request):
        requests.append((request.method, request.url.path))
        return httpx.Response(200, json={"run": {"status": "cancelled"}})

    async def execute(command):
        commands.append(command)
        if command[4] == "resume":
            return 0, '{"run_id":"run-1"}', ""
        return 3, '{"reason":"worker claim"}', ""

    runner = LocalActionRunner(
        config,
        repo_root=root,
        transport=httpx.MockTransport(respond),
        command_executor=execute,
    )
    app = Backend().app(action_runner=runner)
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("2")
        await pilot.pause()
        await pilot.press("a")
        await pilot.pause()
        assert isinstance(app.screen, ControlsModal)
        assert app.screen.query_one("#control-run-id", Input).value == "run-1"
        assert app.screen.query_one("#control-resume-design", Input).value == "ibex"
        assert app.screen.query_one("#control-resume-key", Input).value == "baseline"
        assert await pilot.click("#control-cancel")
        assert not requests
        assert "Confirm Cancel" in str(
            app.screen.query_one("#control-cancel", Button).label
        )
        await pilot.pause(0.25)
        assert await pilot.click("#control-cancel")
        await pilot.pause()
        assert requests == [("POST", "/kernel/runs/run-1/cancel")]
        assert "Cancel accepted" in label(app.screen, "#control-result")
        assert await pilot.click("#control-resume")
        await pilot.pause()
        assert commands[-1][4:] == ["resume", "--design", "ibex", "--key", "baseline"]
        assert "Resume completed" in label(app.screen, "#control-result")

        app.screen.query_one("#dispatch-key", Input).value = "new-candidate"
        app.screen.query_one("#dispatch-capability", Select).value = "flow"
        app.screen.query_one(
            "#dispatch-strategy", Input
        ).value = "agentic=false, num_kill=2"
        await pilot.pause()
        preview = label(app.screen, "#dispatch-preview")
        assert "run --design ibex --capability flow --key new-candidate" in preview
        assert "baseline/result.json" in preview
        assert "--strategy agentic=false --strategy num_kill=2" in preview
        assert await pilot.click("#dispatch-run")
        await pilot.pause()
        assert "WorkPending · worker claim · exit 3" in label(
            app.screen, "#control-result"
        )
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen is app.workspace and app.active_view == "experiments"
        assert "[PENDING] WorkPending" in transcript(app)


async def test_help_and_read_only_controls():
    app = Backend().app()
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("?")
        await pilot.pause()
        assert isinstance(app.screen, HelpModal)
        await pilot.press("q")
        assert app.screen is app.workspace
        await pilot.press("a")
        await pilot.pause()
        assert isinstance(app.screen, ControlsModal)
        assert "Read-only mode" in label(app.screen, "#control-mode")
        assert app.screen.query_one("#control-cancel", Button).disabled
        assert app.screen.query_one("#control-resume", Button).disabled
        assert app.screen.query_one("#dispatch-run", Button).disabled
        await pilot.press("escape")
        assert app.screen is app.workspace
        assert await pilot.click("#nav-help")
        assert isinstance(app.screen, HelpModal)
        await pilot.press("escape")
        assert app.screen is app.workspace


async def test_controls_result_reaches_home_after_modal_closes(local_deployment):
    config, _, root = local_deployment
    started, release = asyncio.Event(), asyncio.Event()

    async def execute(command):
        assert command[4] == "resume"
        started.set()
        await release.wait()
        return 0, '{"run_id":"run-1"}', ""

    runner = LocalActionRunner(config, repo_root=root, command_executor=execute)
    app = Backend().app(action_runner=runner)
    async with app.run_test(size=(140, 42)) as pilot:
        await pilot.press("2")
        await pilot.pause()
        await pilot.press("a")
        assert await pilot.click("#control-resume")
        await pilot.pause()
        assert started.is_set()
        await pilot.press("escape", "1")
        assert app.active_view == "overview"
        release.set()
        await pilot.pause()
        assert "[SYSTEM] Resume completed (exit 0)" in transcript(app)
