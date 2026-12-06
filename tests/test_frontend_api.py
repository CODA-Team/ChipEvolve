"""Exercise BFF routing, EF cursor handling and the HTTP wire contract."""

import errno
import json
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from admin.release import frontend_api
from admin.release.frontend_api import FrontendBff, FrontendHandler, create_server
from chip_evolve.core.config import write

ORIGIN = "http://localhost:5173"
AUTH = {"Authorization": "Bearer local-secret", "Origin": ORIGIN}


def config(tmp_path, base="http://localhost:1"):
    path = tmp_path / "local.json"
    write(
        path,
        {
            "schema_version": "chip-evolve.local.v1",
            "state_root": str(tmp_path),
            "kernel_url": base,
            "data_url": base,
            "designs": {"chip": {"nickname": "native", "sdc": "/local/input.sdc"}},
        },
    )
    return path


def seed_experiments(root):
    campaign = root / "experiments/chip/search"
    write(campaign / "request.json", {"capability": "flow", "design": "chip"})
    write(campaign / "status.json", {"status": "pending"})
    write(
        campaign / "result.json",
        {
            "candidate_results": [{"run_id": "r1"}],
            "delivery_state": "completed",
            "route_drc": 0,
        },
    )
    write(
        campaign / "delivery-recovery.json",
        {"status": "succeeded", "result": str(campaign / "result.json")},
    )
    write(campaign / "branch-outcomes.json", [{"status": "delivered"}])
    write(campaign / "jobs/j/lifecycle.json", {"status": "pending", "run_id": "r1"})
    write(campaign / "imports/old.json", {"status": "succeeded"})
    write(
        root / "experiments/historic/validation/validation-request.json", {"key": "v"}
    )
    (root / "experiments/chip/empty").mkdir()


def test_experiment_reads_and_missing_files(tmp_path):
    bff = FrontendBff(config(tmp_path))
    assert bff.get("/api/experiments") == (200, {"experiments": []})
    assert not (tmp_path / "experiments").exists()
    seed_experiments(tmp_path)
    _, rows = bff.get("/api/experiments")
    assert [row["key"] for row in rows["experiments"]] == ["search", "validation"]
    validation = rows["experiments"][1]
    assert validation["capability"] == "validation" and not validation["has_result"]
    assert validation["status"] == {"status": "in_progress"}
    _, rows = bff.get("/api/experiments?design=chip")
    (row,) = rows["experiments"]
    assert row["status"] == {"status": "pending", "delivery_recovered": True}
    assert row["has_result"] and row["updated_at"].endswith("+00:00")
    assert row["lifecycle"] == [
        {"receipt": "jobs/j/lifecycle.json", "status": "pending", "run_id": "r1"}
    ]
    assert bff.get("/api/experiments/chip/search") == (
        200,
        {
            **row,
            "request": {"capability": "flow", "design": "chip"},
            "result": {
                "delivery_state": "completed",
                "route_drc": 0,
                "candidate_count": 1,
            },
            "branch_outcomes": [{"status": "delivered"}],
        },
    )
    _, summary_rows = bff.get("/api/experiments?design=chip&include_summary=1")
    assert summary_rows["experiments"] == [
        {
            **row,
            "result": {
                "delivery_state": "completed",
                "route_drc": 0,
                "candidate_count": 1,
            },
        }
    ]
    status, detail = bff.get("/api/experiments/historic/validation")
    assert status == 200 and detail["result"] is None
    assert "branch_outcomes" not in detail
    assert bff.get("/api/experiments/chip/empty") == (404, {"error": "not_found"})
    assert bff.get("/api/experiments/chip/missing")[0] == 404
    assert bff.get("/api/unknown")[0] == 404


@pytest.mark.parametrize(
    "target",
    [
        "/api/experiments/chip/..",
        "/api/experiments/chip/%2E%2e",
        "/api/experiments/chip/a%2Fb",
        "/api/experiments/chip/a/b",
        "/api/experiments/chip/%252Foutside",
        "/api/experiments/chip/a%5Cb",
        "/api/experiments?design=..%2Fother",
        "/api/runs/%2e%2e",
        "/api/snapshots/s/../health",
        "/api/snapshots/s/%252E%252E/health",
        "/api/snapshots/s/obj%2F..%2Fhealth",
        "/api/snapshots/s/%2e%2e%5Chealth",
    ],
)
def test_invalid_paths_are_rejected_before_access(tmp_path, monkeypatch, target):
    bff = FrontendBff(config(tmp_path))
    monkeypatch.setattr(
        bff, "fetch", lambda *a, **kw: pytest.fail("proxied invalid path")
    )
    assert bff.get(target) == (400, {"error": "invalid_path"})


def test_experiment_symlinks_cannot_expose_unrelated_receipts(tmp_path):
    bff = FrontendBff(config(tmp_path))
    seed_experiments(tmp_path)
    outside = tmp_path / "outside"
    write(outside / "request.json", {"capability": "private"})
    link = tmp_path / "experiments/chip/outside"
    link.symlink_to(outside, target_is_directory=True)
    result = link.parent / "search/result.json"
    result.unlink()
    result.symlink_to(outside / "request.json")
    assert bff.get("/api/experiments/chip/outside")[0] == 404
    assert bff.get("/api/experiments/chip/search")[1]["result"] is None


class Services:
    """EF and DF wire shapes used by both transport-independent and HTTP tests."""

    def __init__(self):
        self.requests = []
        self.detail_calls = 0

    def respond(self, target):
        self.requests.append(target)
        parsed = urlsplit(target)
        query = parse_qs(parsed.query)
        path = parsed.path
        if path in {"/kernel/health", "/health"}:
            return 200, {"status": "ok"}
        if path == "/designs":
            return 200, {"data": {"designs": [{"design_id": "historic"}]}}
        if path == "/kernel/runs":
            return 200, {"runs": [{"run_id": "r1"}]}
        if path == "/kernel/runs/r1":
            self.detail_calls += 1
            return 200, {
                "run": {
                    "run_id": "r1",
                    "status": "running" if self.detail_calls == 1 else "succeeded",
                    "stages": [{"attempts": [{"attempt_id": "a1"}]}],
                }
            }
        if path == "/kernel/runs/r1/timeline":
            event = "e2" if "after_event_id" in query else "e1"
            return 200, {"timeline": [{"event_id": event}]}
        if path == "/kernel/runs/r1/logs":
            offset = int(query["offset"][0])
            return 200, {
                "logs": {
                    "attempt_id": query["attempt_id"][0],
                    "offset": offset,
                    "next_offset": offset + 3,
                    "content": "a\nb",
                    "truncated": False,
                }
            }
        if path.startswith("/snapshots"):
            return 200, {"data": {"target": target}}
        return 404, {"error": "upstream_not_found"}


@pytest.fixture
def bff_services(tmp_path, monkeypatch):
    services = Services()
    bff = FrontendBff(config(tmp_path))

    def open_upstream(url, *, timeout):
        assert 0 < timeout <= 5
        code, payload = services.respond(url.removeprefix("http://localhost:1"))
        response = BytesIO(json.dumps(payload).encode())
        if code != 200:
            raise HTTPError(url, code, "upstream error", {}, response)
        response.code = code
        return response

    monkeypatch.setattr(bff.opener, "open", open_upstream)
    return bff, services


def test_proxy_routes_preserve_upstream_shapes_and_queries(bff_services):
    bff, services = bff_services
    assert bff.get("/api/health") == (
        200,
        {
            "service": "chipevolve-frontend-bff",
            "status": "ok",
            "kernel": {"status": "ok"},
            "data": {"status": "ok"},
            "designs": [{"design_id": "chip", "nickname": "native"}],
        },
    )
    assert bff.get("/api/designs")[1]["catalog"]["data"]["designs"] == [
        {"design_id": "historic"}
    ]
    assert bff.get(
        "/api/runs?design_id=chip&status=queued&project_id=p&plugin_id=t&limit=2&offset=1&ignored=x"
    ) == (200, {"runs": [{"run_id": "r1"}]})
    assert bff.get("/api/runs/r1")[1]["run"]["status"] == "running"
    assert (
        bff.get("/api/runs/r1/logs?attempt_id=a1&offset=3&max_bytes=10&ignored=x")[1][
            "logs"
        ]["next_offset"]
        == 6
    )
    assert bff.get("/api/runs/r1/timeline?after_event_id=e1&limit=1&ignored=x")[1] == {
        "timeline": [{"event_id": "e2"}]
    }
    for target in (
        "/snapshots?detail=full",
        "/snapshots/s/records/a%2Fb?name=a%2fb&name=a+b",
    ):
        assert bff.get("/api" + target) == (200, {"data": {"target": target}})
    assert bff.get("/api/runs/missing") == (404, {"error": "upstream_not_found"})
    assert services.requests == [
        "/kernel/health",
        "/health",
        "/designs",
        "/kernel/runs?design_id=chip&status=queued&project_id=p&plugin_id=t&limit=2&offset=1",
        "/kernel/runs/r1",
        "/kernel/runs/r1/logs?attempt_id=a1&offset=3&max_bytes=10",
        "/kernel/runs/r1/timeline?after_event_id=e1&limit=1",
        "/snapshots?detail=full",
        "/snapshots/s/records/a%2Fb?name=a%2fb&name=a+b",
        "/kernel/runs/missing",
    ]


def test_degraded_health_and_catalog(tmp_path, monkeypatch):
    bff = FrontendBff(config(tmp_path))

    def offline(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(bff.opener, "open", offline)
    assert bff.get("/api/health")[1]["status"] == "degraded"
    assert bff.get("/api/health")[1]["data"] == {
        "status": "unavailable",
        "http_status": 502,
    }
    assert bff.get("/api/designs")[1]["catalog"] is None
    assert bff.get("/api/runs") == (502, {"error": "upstream_unavailable"})


def test_events_use_incremental_cursors_and_close_at_terminal(
    bff_services, monkeypatch
):
    bff, services = bff_services
    sleeps = []
    monkeypatch.setattr(frontend_api.time, "sleep", sleeps.append)
    code, stream = bff.get("/api/runs/r1/events?poll_ms=0&max_seconds=2")
    assert code == 200
    events = list(stream)
    assert [name for name, _ in events] == ["status", "timeline", "log"] * 2 + ["done"]
    assert events[-1] == ("done", {"reason": "terminal", "status": "succeeded"})
    assert sleeps == [0.1]
    assert services.requests[-2:] == [
        "/kernel/runs/r1/timeline?limit=100&after_event_id=e1",
        "/kernel/runs/r1/logs?attempt_id=a1&offset=3&max_bytes=65536",
    ]
    assert bff.get("/api/runs/r1/events?max_seconds=word") == (
        400,
        {"error": "invalid_max_seconds"},
    )


def test_events_deadline_and_clamp(bff_services, monkeypatch):
    bff, _ = bff_services
    sleeps = []
    monkeypatch.setattr(
        frontend_api,
        "time",
        SimpleNamespace(monotonic=lambda: sum(sleeps), sleep=sleeps.append),
    )
    code, stream = bff.get("/api/runs/r1/events?poll_ms=9999&max_seconds=0")
    assert code == 200
    assert list(stream)[-1] == ("done", {"reason": "timeout", "status": "running"})
    assert sleeps == [1]


class MemorySocket:
    def __init__(self, request):
        self.input = BytesIO(request)
        self.output = bytearray()
        self.timeouts = []

    def makefile(self, mode, *args):
        assert mode == "rb"
        return self.input

    def sendall(self, data):
        self.output.extend(data)

    def settimeout(self, value):
        self.timeouts.append(value)


@pytest.mark.parametrize(
    ("method", "headers", "expected", "cors"),
    [
        ("GET", {}, 401, False),
        ("GET", {**AUTH, "Authorization": "Bearer wrong"}, 401, True),
        ("GET", AUTH, 200, True),
        ("GET", {**AUTH, "Origin": "http://localhost:5173.evil"}, 200, False),
        ("POST", {}, 401, False),
        ("POST", AUTH, 405, True),
        ("OPTIONS", {"Origin": ORIGIN}, 204, True),
        ("OPTIONS", {"Origin": "https://other.example"}, 204, False),
    ],
)
def test_handler_auth_cors_and_preflight(bff_services, method, headers, expected, cors):
    bff, services = bff_services
    header_lines = "".join(f"{key}: {value}\r\n" for key, value in headers.items())
    sock = MemorySocket(f"{method} /api/health HTTP/1.1\r\n{header_lines}\r\n".encode())
    server = SimpleNamespace(bff=bff, cors_origins={ORIGIN}, token=b"local-secret")
    FrontendHandler(sock, ("127.0.0.1", 12345), server)
    head, body = bytes(sock.output).split(b"\r\n\r\n", 1)
    assert head.split(b" ")[1] == str(expected).encode()
    assert sock.timeouts == [30.0]
    if cors:
        assert f"Access-Control-Allow-Origin: {ORIGIN}".encode() in head
        assert b"Access-Control-Allow-Methods: GET, OPTIONS" in head
        assert b"Access-Control-Allow-Headers: Content-Type, Authorization" in head
        assert b"Vary: Origin" in head
    else:
        assert b"Access-Control-" not in head
    if expected == 401:
        assert json.loads(body) == {"error": "unauthorized"}
    if expected == 204:
        assert not body
    if expected == 405:
        assert b"Allow: GET, OPTIONS" in head
        assert json.loads(body) == {"error": "method_not_allowed"}
    if expected != 200:
        assert not services.requests


def test_handler_sse_wire_format_without_socket_permissions(bff_services, monkeypatch):
    bff, _ = bff_services
    monkeypatch.setattr(frontend_api.time, "sleep", lambda _: None)
    sock = MemorySocket(
        b"GET /api/runs/r1/events HTTP/1.1\r\nOrigin: https://other.example\r\n\r\n"
    )
    FrontendHandler(
        sock,
        ("127.0.0.1", 12345),
        SimpleNamespace(bff=bff, cors_origins=(), token=None),
    )
    head, body = bytes(sock.output).split(b"\r\n\r\n", 1)
    assert (
        b"Content-Type: text/event-stream" in head
        and b"Cache-Control: no-cache" in head
    )
    assert b"Access-Control-" not in head
    assert sock.timeouts == [30.0, 330.0]
    events = [event.split(b"\n") for event in body.rstrip().split(b"\n\n")]
    assert [lines[0] for lines in events] == [
        b"event: status",
        b"event: timeline",
        b"event: log",
    ] * 2 + [b"event: done"]
    assert json.loads(events[2][1].removeprefix(b"data: "))["logs"]["content"] == "a\nb"


def test_non_loopback_rejected_before_binding(tmp_path):
    for host in ("0.0.0.0", "::", "example.com"):
        with pytest.raises(ValueError, match="loopback"):
            create_server(tmp_path / "missing.json", host=host)


@contextmanager
def serving(server):
    with server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def test_frontend_http_integration(tmp_path):
    services = Services()

    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            code, payload = services.respond(self.path)
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    seed_experiments(tmp_path)
    with ExitStack() as stack:
        try:
            upstream = stack.enter_context(
                serving(ThreadingHTTPServer(("127.0.0.1", 0), Upstream))
            )
            port = stack.enter_context(
                serving(
                    create_server(
                        config(tmp_path, f"http://127.0.0.1:{upstream}"),
                        host="localhost",
                        cors_origins=(ORIGIN,),
                        token="local-secret",
                    )
                )
            )
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EPERM}:
                pytest.skip(f"loopback sockets unavailable: {error}")
            raise
        conn = HTTPConnection("127.0.0.1", port, timeout=3)
        stack.callback(conn.close)
        conn.request("OPTIONS", "/api/health", headers={"Origin": ORIGIN})
        with conn.getresponse() as response:
            assert (
                response.status == 204
                and response.getheader("Access-Control-Allow-Origin") == ORIGIN
            )
        conn.request("GET", "/api/health")
        with conn.getresponse() as response:
            assert response.status == 401 and json.load(response) == {
                "error": "unauthorized"
            }
        for target, status in (
            ("/api/health", 200),
            ("/api/designs", 200),
            ("/api/experiments", 200),
            ("/api/experiments/chip/search", 200),
            ("/api/experiments/chip/%2e%2e", 400),
            ("/api/runs?limit=2", 200),
            ("/api/runs/missing", 404),
            ("/api/runs/r1/logs?attempt_id=a1&offset=0", 200),
            ("/api/runs/r1/timeline?limit=1", 200),
            ("/api/snapshots/s?detail=full", 200),
        ):
            conn.request("GET", target, headers=AUTH)
            with conn.getresponse() as response:
                assert response.status == status, target
                assert response.getheader("Access-Control-Allow-Origin") == ORIGIN
                assert isinstance(json.load(response), dict)
        conn.request(
            "GET", "/api/runs/r1/events?poll_ms=100&max_seconds=2", headers=AUTH
        )
        with conn.getresponse() as response:
            assert response.status == 200
            assert response.getheader("Content-Type").startswith("text/event-stream")
            assert response.readline() == b"event: status\n"
            assert (
                json.loads(response.readline().removeprefix(b"data: "))["run"]["status"]
                == "running"
            )
            assert (
                b'event: done\ndata: {"reason": "terminal", "status": "succeeded"}\n\n'
                in response.read()
            )
