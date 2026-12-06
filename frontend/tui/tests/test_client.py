import httpx
import pytest
from chipevolve_tui.client import BffClient, BffError


async def test_all_json_endpoints_use_exact_paths_and_queries():
    expected = iter(
        [
            ("/api/health", {}, {"service": "chipevolve-frontend-bff"}),
            ("/api/designs", {}, {"designs": [], "catalog": None}),
            ("/api/experiments", {"include_summary": "1"}, {"experiments": []}),
            ("/api/experiments", {"design": "chip A"}, {"experiments": []}),
            (
                "/api/experiments/chip%20A/qor%231",
                {},
                {"status": {"status": "in_progress"}},
            ),
            ("/api/runs", {"limit": "100", "offset": "0"}, {"runs": []}),
            (
                "/api/runs",
                {
                    "design_id": "chip A",
                    "status": "queued",
                    "limit": "30",
                    "offset": "80",
                },
                {"runs": []},
            ),
            ("/api/runs/run-1", {}, {"run": {"run_id": "run-1"}}),
            (
                "/api/runs/run-1/logs",
                {"offset": "0", "max_bytes": "65536"},
                {"logs": {"content": ""}},
            ),
            (
                "/api/runs/run-1/logs",
                {"attempt_id": "a:1", "offset": "15", "max_bytes": "1024"},
                {"logs": {"next_offset": 28}},
            ),
            ("/api/runs/run-1/timeline", {"limit": "100"}, {"timeline": []}),
            (
                "/api/runs/run-1/timeline",
                {"after_event_id": "ev-2", "limit": "5"},
                {"timeline": []},
            ),
            (
                "/api/snapshots",
                {},
                {"status": "available", "missing": [], "data": {"snapshots": []}},
            ),
            (
                "/api/snapshots",
                {"design_id": "chip A", "run_id": "run-1"},
                {"data": {"snapshots": []}},
            ),
            ("/api/snapshots/s%2F1/summary", {}, {"data": {"snapshot": {}}}),
            (
                "/api/snapshots/s%2F1/metrics",
                {"limit": "100"},
                {"data": {"metrics": []}},
            ),
            (
                "/api/snapshots/s%2F1/timing-paths",
                {"limit": "50", "sort": "slack", "order": "worst"},
                {"data": {"timing_paths": []}},
            ),
            (
                "/api/snapshots/s%2F1/timing-paths",
                {"check": "hold", "limit": "8", "sort": "slack", "order": "worst"},
                {"data": {"timing_paths": []}},
            ),
            (
                "/api/snapshots/s%2F1/timing-paths/p%2Fa/points",
                {"limit": "100"},
                {"data": {"timing_points": []}},
            ),
            (
                "/api/snapshots/s%2F1/routing-totals",
                {},
                {
                    "status": "partial",
                    "missing": ["vias"],
                    "data": {"segment_count": 42},
                },
            ),
        ]
    )
    observed = []

    def respond(request: httpx.Request) -> httpx.Response:
        path, params, payload = next(expected)
        assert request.method == "GET"
        assert request.url.raw_path.split(b"?")[0].decode() == path
        assert dict(request.url.params) == params
        assert request.headers["Authorization"] == "Bearer secret"
        observed.append(payload)
        return httpx.Response(200, json=payload)

    async with BffClient(
        "http://local", token="secret", transport=httpx.MockTransport(respond)
    ) as client:
        received = [
            await client.health(),
            await client.designs(),
            await client.experiments(),
            await client.experiments("chip A", include_summary=False),
            await client.experiment_detail("chip A", "qor#1"),
            await client.runs(),
            await client.runs("chip A", "queued", 30, 80),
            await client.run_detail("run-1"),
            await client.run_logs("run-1"),
            await client.run_logs("run-1", attempt_id="a:1", offset=15, max_bytes=1024),
            await client.run_timeline("run-1"),
            await client.run_timeline("run-1", after_event_id="ev-2", limit=5),
            await client.snapshots(),
            await client.snapshots("chip A", "run-1"),
            await client.snapshot_summary("s/1"),
            await client.snapshot_metrics("s/1"),
            await client.snapshot_timing_paths("s/1"),
            await client.snapshot_timing_paths("s/1", check="hold", limit=8),
            await client.snapshot_timing_path_points("s/1", "p/a"),
            await client.snapshot_routing_totals("s/1"),
        ]
    assert received == observed
    assert next(expected, None) is None


@pytest.mark.parametrize(
    ("status", "payload", "message"),
    [
        (401, {"error": "unauthorized"}, "HTTP 401 · unauthorized"),
        (502, {"error": "upstream_unavailable"}, "HTTP 502 · upstream_unavailable"),
        (
            404,
            {
                "status": "not_found",
                "missing": ["snapshot"],
                "data": {"error": "missing snapshot"},
            },
            "HTTP 404 · not_found · missing snapshot · missing snapshot",
        ),
        (200, None, "Expected a JSON object"),
        (500, None, "HTTP 500"),
    ],
)
async def test_error_preserves_status_and_envelope(status, payload, message):
    def respond(request: httpx.Request) -> httpx.Response:
        assert "Authorization" not in request.headers
        return (
            httpx.Response(status, json=payload)
            if payload is not None
            else httpx.Response(status, text="plain text")
        )

    async with BffClient(
        "http://local", transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(BffError) as caught:
            await client.health()
    assert str(caught.value) == message
    assert caught.value.status == status
    assert caught.value.payload == payload


class ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


async def test_sse_multiline_chunking_crlf_comments_and_multiple_events():
    stream = ChunkStream(
        [
            b"\xef\xbb",
            b"\xbf: heartbeat\r\n\r\nevent: sta",
            b'tus\r\ndata: {"run":\r\ndata: {"status":"running"}}\r\n\r\n',
            b'event: timeline\ndata: {"timeline":[{"event_id":"e1"}]}\n\n',
            b'event: log\ndata: {"logs":{"content":"\xc2',
            b'\xb5"}}\n\n',
            b'event: done\ndata: {"reason":"terminal","status":"succeeded"}\n\n',
            b'data: {"incomplete":true}\n',
        ]
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/runs/run-1/events"
        assert dict(request.url.params) == {"poll_ms": "500", "max_seconds": "30"}
        assert request.headers["Accept"] == "text/event-stream"
        assert request.headers["Authorization"] == "Bearer secret"
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, stream=stream
        )

    async with BffClient(
        "http://local", token="secret", transport=httpx.MockTransport(respond)
    ) as client:
        assert [event async for event in client.stream_run_events("run-1")] == [
            ("status", {"run": {"status": "running"}}),
            ("timeline", {"timeline": [{"event_id": "e1"}]}),
            ("log", {"logs": {"content": "µ"}}),
            ("done", {"reason": "terminal", "status": "succeeded"}),
        ]
    assert stream.closed


async def test_sse_http_errors_and_malformed_events_are_bff_errors():
    replies = iter(
        [
            httpx.Response(502, json={"error": "upstream_unavailable"}),
            httpx.Response(200, text="event: log\ndata: bad\n\n"),
        ]
    )
    async with BffClient(
        "http://local", transport=httpx.MockTransport(lambda _: next(replies))
    ) as client:
        with pytest.raises(BffError) as caught:
            await anext(client.stream_run_events("r"))
        assert caught.value.status == 502
        assert caught.value.payload == {"error": "upstream_unavailable"}
        with pytest.raises(BffError, match="Invalid SSE JSON"):
            await anext(client.stream_run_events("r"))


async def test_transport_error():
    def respond(request):
        raise httpx.ConnectError("connection failed", request=request)

    async with BffClient(
        "http://local", transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(BffError, match="ConnectError") as caught:
            await client.health()
        assert caught.value.status is None
