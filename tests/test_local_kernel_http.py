"""Single-machine HTTP surface preserves lifecycle and evidence, without accounts."""

import base64
import hashlib
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest
from openroad_platform_client import KernelClient, KernelError, LocalFirstKernelClient
from openroad_platform_contracts import AttemptStatus, RuntimeStatus, TaskSpec
from openroad_platform_gateway import Response, Router, build_router, make_handler
from openroad_platform_gateway.bootstrap import KernelPaths, build_kernel
from openroad_platform_gateway.router import (
    MAX_RESPONSE_BYTES,
    HttpError,
    LocalHTTPServer,
    Request,
)
from openroad_platform_runtime import RuntimeWorker
from openroad_platform_runtime.adapter import LOG_FILENAME

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def local(tmp_path, request):
    kernel = build_kernel(
        KernelPaths.of(tmp_path / "state", ROOT / "plugins", ROOT / "admissions")
    )
    server = LocalHTTPServer(("127.0.0.1", 0), make_handler(build_router(kernel)))
    http_thread = threading.Thread(target=server.serve_forever)
    http_thread.start()
    stop = threading.Event()
    worker = RuntimeWorker(kernel.store, kernel.runtime, idle_seconds=0.02)
    worker_thread = threading.Thread(target=worker.serve_forever, args=(stop,))
    running = getattr(request, "param", True)
    if running:
        worker_thread.start()
    yield KernelClient(f"http://127.0.0.1:{server.server_port}"), kernel
    stop.set()
    if running:
        worker_thread.join(timeout=20)
    assert not worker_thread.is_alive()
    server.shutdown()
    server.server_close()
    http_thread.join()
    kernel.store.close()


def task(task_id="t1"):
    return {
        "schema_version": 3,
        "task_id": task_id,
        "project_id": "test",
        "design_id": "chip",
        "plugin_id": "example-reporter",
        "inputs": {"records": [1, 2, 3, 4]},
        "timeout_seconds": 30,
    }


@pytest.fixture
def kernel(tmp_path):
    paths = KernelPaths.of(tmp_path / "state", ROOT / "plugins", ROOT / "admissions")
    kernel = build_kernel(paths)
    with kernel.store:
        yield kernel


@pytest.fixture
def kernel_routes(kernel):
    router = build_router(kernel)

    def post(path, *, query=None, body=None):
        route, params = router.match("POST", path)
        return route.handler(Request("POST", path, params, query or {}, {}, body))

    return post, kernel


def exchange(handler, method, path, *, origin=None, body=b""):
    request = f"{method} {path} HTTP/1.1\r\nConnection: close\r\n"
    if origin is not None:
        request += f"Origin: {origin}\r\n"
    if body:
        request += f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
    connection = Mock()
    connection.makefile.return_value = BytesIO(request.encode("ascii") + b"\r\n" + body)
    reply = BytesIO()
    connection.sendall.side_effect = reply.write
    handler(connection, ("127.0.0.1", 12345), None)
    connection.settimeout.assert_called_once_with(30.0)
    reply.seek(0)
    connection.makefile.return_value = reply
    response = http.client.HTTPResponse(connection)
    response.begin()
    return response


def test_log_attempt_cursor_and_run_wide_cap(kernel, tmp_path):
    run = kernel.runtime.submit(TaskSpec.from_dict(task()))
    stage_id = kernel.store.list_stages(run.run_id)[0].stage_run_id
    first = kernel.store.start_attempt(
        stage_id, worker_id="worker", workspace=tmp_path / "first", lease_seconds=30
    )
    kernel.store.finish_attempt(
        first.attempt_id, AttemptStatus.FAILED, run_status=RuntimeStatus.RETRY_WAIT
    )
    second = kernel.store.start_attempt(
        stage_id, worker_id="worker", workspace=tmp_path / "second", lease_seconds=30
    )
    handler = make_handler(build_router(kernel))
    endpoint = f"/kernel/runs/{run.run_id}/logs"
    cursor = f"{endpoint}?attempt_id={second.attempt_id}&max_bytes=2"

    def logs(path):
        response = exchange(handler, "GET", path)
        assert response.status == 200
        return json.loads(response.read())["logs"]

    empty = logs(f"{cursor}&offset=1")
    assert (empty["content"], empty["next_offset"], empty["truncated"]) == ("", 1, False)
    for attempt, data in ((first, b"abc"), (second, b"DEFG")):
        workspace = Path(attempt.workspace)
        workspace.mkdir()
        (workspace / LOG_FILENAME).write_bytes(data)

    page = logs(f"{cursor}&offset=1")
    assert page == {
        "run": run.run_id, "attempt_id": second.attempt_id, "offset": 1,
        "next_offset": 3, "max_bytes": 2, "truncated": True, "content": "EF",
    }
    tail = logs(f"{cursor}&offset={page['next_offset']}")
    assert (tail["content"], tail["next_offset"], tail["truncated"]) == ("G", 4, False)
    for limit, content, truncated in ((3, "abc", True), (5, "abcDE", True), (7, "abcDEFG", False)):
        assert logs(f"{endpoint}?max_bytes={limit}") == {
            "run": run.run_id, "offset": 0, "max_bytes": limit,
            "content": content, "truncated": truncated,
        }
    unknown = exchange(handler, "GET", f"{endpoint}?attempt_id=missing")
    assert unknown.status == 400
    assert json.loads(unknown.read()) == {"error": "unknown attempt_id: missing"}


def test_timeline_event_cursor_and_limit(kernel):
    run = kernel.runtime.submit(TaskSpec.from_dict(task()))
    event_ids = [
        kernel.store.record_event(run.run_id, f"test.event{i}", {}, producer="test").event_id
        for i in range(3)
    ]
    timeline = kernel.index.timeline
    assert [event["event_id"] for event in timeline(run.run_id)][-3:] == event_ids
    assert timeline(run.run_id, after_event_id=event_ids[-1]) == []
    assert timeline(run.run_id, limit=1) == timeline(run.run_id)[:1]

    handler = make_handler(build_router(kernel))
    endpoint = f"/kernel/runs/{run.run_id}/timeline"
    response = exchange(handler, "GET", f"{endpoint}?after_event_id={event_ids[0]}&limit=1")
    assert response.status == 200
    assert [event["event_id"] for event in json.loads(response.read())["timeline"]] == event_ids[1:2]
    for query, error in (
        ("after_event_id=missing", "unknown after_event_id: missing"),
        ("limit=0", "limit must be between 1 and 1000"),
        ("limit=1001", "limit must be between 1 and 1000"),
        ("limit=bad", "limit must be an integer"),
    ):
        failure = exchange(handler, "GET", f"{endpoint}?{query}")
        assert failure.status == 400
        assert json.loads(failure.read()) == {"error": error}


def test_client_forwards_log_and_timeline_cursors(monkeypatch):
    client = KernelClient("http://127.0.0.1:19700")
    call = Mock(return_value={"logs": {}, "timeline": []})
    monkeypatch.setattr(client, "_call", call)
    client.logs("run", attempt_id="attempt", offset=3, max_bytes=5)
    call.assert_called_once_with(
        "GET", "/kernel/runs/run/logs", query={"offset": 3, "max_bytes": 5, "attempt_id": "attempt"}
    )
    call.reset_mock()
    client.timeline("run", after_event_id="event", limit=10)
    call.assert_called_once_with(
        "GET", "/kernel/runs/run/timeline", query={"after_event_id": "event", "limit": 10}
    )


def test_oversized_submit_returns_compact_created_response(kernel, monkeypatch):
    original_detail = kernel.index.run_detail
    padding = "é" * (MAX_RESPONSE_BYTES // 4)  # JSON escaping expands each character.
    monkeypatch.setattr(
        kernel.index, "run_detail", lambda run_id: {**original_detail(run_id), "padding": padding}
    )
    response = exchange(
        make_handler(build_router(kernel)), "POST", "/kernel/runs",
        body=json.dumps({"task": task()}).encode(),
    )
    assert response.status == 201
    run = kernel.store.find_run_by_task_id(task()["task_id"])
    assert run is not None
    assert json.loads(response.read()) == {"run": {
        "run_id": run.run_id, "task_id": run.task_id, "status": "queued", "truncated": True,
    }}


def test_cors_allows_exact_origins_and_handles_preflight():
    router = Router()
    router.get("/check", lambda request: Response.json({"ok": True}))
    allowed = "http://localhost:5173"
    handler = make_handler(router, cors_origins=(allowed,))
    normal = exchange(handler, "GET", "/check", origin=allowed)
    assert normal.status == 200
    assert normal.getheader("Access-Control-Allow-Origin") == allowed
    assert normal.getheader("Vary") == "Origin"
    assert normal.getheader("Access-Control-Allow-Methods") is None
    preflight = exchange(handler, "OPTIONS", "/check", origin=allowed)
    assert preflight.status == 204
    assert preflight.getheader("Access-Control-Allow-Origin") == allowed
    assert preflight.getheader("Vary") == "Origin"
    assert preflight.getheader("Access-Control-Allow-Methods") == "GET, POST, OPTIONS"
    assert preflight.getheader("Access-Control-Allow-Headers") == "Content-Type, Authorization"
    assert preflight.getheader("Content-Length") is None
    assert preflight.read() == b""

    for method, status in (("GET", 200), ("OPTIONS", 204)):
        denied = exchange(handler, method, "/check", origin="http://localhost:5174")
        assert denied.status == status
        assert not any(name.lower().startswith("access-control-") for name, _ in denied.getheaders())
        assert denied.getheader("Vary") is None
    disabled = exchange(make_handler(router), "OPTIONS", "/check", origin=allowed)
    assert disabled.status == 405
    assert disabled.getheader("Access-Control-Allow-Origin") is None


def test_cancel_route_returns_settled_run_and_missing_run_is_404(kernel_routes):
    post, kernel = kernel_routes
    submitted = post("/kernel/runs", body={"task": task("late-cancel")})
    run_id = submitted.body["run"]["run_id"]
    assert kernel.runtime.execute_once(run_id).status.value == "succeeded"

    response = post(f"/kernel/runs/{run_id}/cancel")
    assert response.status == 200
    assert response.body["run"]["status"] == "succeeded"
    with pytest.raises(HttpError) as absent:
        post("/kernel/runs/absent/cancel")
    assert absent.value.status == 404
    assert str(absent.value) == "run not found: absent"


@pytest.mark.parametrize("final", [False, True])
def test_concurrent_upload_chunks_at_same_offset_conflict(kernel_routes, monkeypatch, tmp_path, final):
    post, kernel = kernel_routes
    endpoint = "/kernel/inputs/chunk"
    upload_id = "concurrent-upload-token"
    upload_path = kernel.store.objects_root / "uploads" / upload_id
    data = b"first chunk"
    query = {"upload_id": [upload_id], "offset": ["0"], "final": [str(final)]}
    appending, release = threading.Event(), threading.Event()
    original_open = Path.open

    def pause_first_append(path, mode="r", *args, **kwargs):
        if path == upload_path and mode == "ab" and not appending.is_set():
            appending.set()
            assert release.wait(5)
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", pause_first_append)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(post, endpoint, query=query, body=data)
        try:
            assert appending.wait(5)
            duplicate = pool.submit(post, endpoint, query=query, body=b"duplicate")
            with pytest.raises(TimeoutError):
                duplicate.result(timeout=0.3)
        finally:
            release.set()
        response = first.result(timeout=5)
        with pytest.raises(HttpError) as conflict:
            duplicate.result(timeout=5)
        assert conflict.value.status == 409

    if not final:
        assert response.status == 200
        assert response.body["offset"] == len(data)
        response = post(endpoint, query={**query, "offset": [str(len(data))], "final": ["true"]}, body=b"")
    assert response.status == 201
    uploaded = response.body["input"]
    destination = tmp_path / "uploaded"
    kernel.store.materialize_input(uploaded["input_id"], destination)
    assert destination.read_bytes() == data


def terminal(client, run_id):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        run = client.run(run_id)
        if run["status"] in ("succeeded", "failed", "cancelled", "timed_out", "lost"):
            return run
        time.sleep(0.03)
    raise AssertionError("run never reached a terminal state")


def test_full_batch_connections_survive_until_dispatch_starts():
    router = Router()
    router.get("/check", lambda request: Response.json({"ok": True}))
    connections = []
    with LocalHTTPServer(("127.0.0.1", 0), make_handler(router)) as server:
        thread = threading.Thread(target=server.serve_forever)
        try:
            # A brief dispatch delay must not discard the native 50-leaf burst.
            for _ in range(50):
                connection = http.client.HTTPConnection(
                    "127.0.0.1", server.server_port, timeout=2
                )
                connections.append(connection)
                connection.connect()
            thread.start()
            for connection in connections:
                connection.request("GET", "/check", headers={"Connection": "close"})
                response = connection.getresponse()
                assert response.status == 200
                assert json.loads(response.read()) == {"ok": True}
        finally:
            for connection in connections:
                connection.close()
            if thread.ident is not None:
                server.shutdown()
                thread.join(timeout=10)
                assert not thread.is_alive()


@pytest.mark.parametrize("local", [False], indirect=True)
def test_fifty_clients_upload_all_stage_inputs_with_exact_hashes(local):
    client, _ = local
    barrier = threading.Barrier(50)

    def upload(slot):
        own = KernelClient(client.base_url)
        barrier.wait(timeout=10)
        results = []
        for name, size in (("profile", 7500), ("config", 1400), ("sdc", 500)):
            body = f"{slot}:{name}".encode().ljust(size, b" ")
            uploaded = own.upload_input(body)
            assert uploaded["sha256"] == hashlib.sha256(body).hexdigest()
            results.append(uploaded["input_id"])
        return results

    with ThreadPoolExecutor(max_workers=50) as pool:
        bundles = list(pool.map(upload, range(50)))
    assert len(bundles) == 50
    assert len({input_id for bundle in bundles for input_id in bundle}) == 150


def test_http_runs_progress_resources_artifacts_and_durable_store(local, tmp_path):
    client, kernel = local
    assert client.runs() == []
    health = client.health()
    assert health["status"] == "ok"
    assert health["state_root"] == str(tmp_path / "state")
    expected_cpu, expected_memory = kernel.runtime.config.budget()
    assert health["capacity"]["budget_cpu_cores"] == expected_cpu
    assert health["capacity"]["budget_memory_bytes"] == expected_memory
    assert client.runs() == []
    run = client.submit(task(), idempotency_key="one")["run"]
    assert (
        client.submit(task(), idempotency_key="one")["run"]["run_id"] == run["run_id"]
    )
    detail = terminal(client, run["run_id"])
    assert detail["status"] == "succeeded"
    assert detail["stages"] and detail["stages"][0]["attempts"]
    artifacts = client.artifacts(run["run_id"])
    assert {row["kind"] for row in artifacts} == {"summary", "log"}
    filtered = client._call(
        "GET", f"/kernel/runs/{run['run_id']}/artifacts?kind=summary"
    )
    assert {row["kind"] for row in filtered["artifacts"]} == {"summary"}
    report = next(row for row in artifacts if row["kind"] == "summary")
    assert (
        client.artifact_excerpt(run["run_id"], report["artifact_id"])["sha256"]
        == report["sha256"]
    )
    assert client.resources(run["run_id"])["capacity"] == health["capacity"]
    assert kernel.store.list_events(run["run_id"])
    assert not (tmp_path / "state/identity.db").exists()
    assert (
        client.runs(design_id="chip", status="succeeded")[0]["run_id"] == run["run_id"]
    )


@pytest.mark.parametrize("locator_fails", [True, False], ids=["error", "missing-path"])
def test_local_first_client_downloads_when_locator_cannot_be_used(
    tmp_path, monkeypatch, locator_fails
):
    client = LocalFirstKernelClient("http://127.0.0.1:19700")
    body = b"artifact bytes"
    digest = hashlib.sha256(body).hexdigest()
    route = "/kernel/runs/run/artifacts/artifact"
    offsets = []

    def call(method, path, *, query=None):
        assert method == "GET"
        if path == route + "/locator":
            if locator_fails:
                raise KernelError("locator unavailable", status=404)
            return {"locator": {"path": str(tmp_path / "missing"),
                                "size_bytes": len(body), "sha256": digest}}
        assert path == route + "/chunk"
        offset = query["offset"]
        assert query["max_bytes"] == 8
        offsets.append(offset)
        return {
            "data_base64": base64.b64encode(body[offset:offset + 8]).decode(),
            "sha256": digest,
            "truncated": offset + 8 < len(body),
        }

    monkeypatch.setattr(client, "_call", call)
    destination = tmp_path / "downloaded"
    result = client.download_artifact_to("run", "artifact", str(destination), chunk_size=8)
    assert offsets == [0, 8]
    assert destination.read_bytes() == body
    assert result == {
        "path": str(destination),
        "size_bytes": len(body),
        "sha256": digest,
        "source": "download",
    }


def test_artifact_download_rejects_empty_truncated_chunk(tmp_path, monkeypatch):
    client = KernelClient("http://127.0.0.1:19700")
    digest = hashlib.sha256(b"prefix and remaining bytes").hexdigest()
    chunks = iter((b"prefix", b""))
    offsets = []

    def artifact_chunk(run_id, artifact_id, *, offset, max_bytes):
        offsets.append(offset)
        return {"data_base64": base64.b64encode(next(chunks)).decode(),
                "sha256": digest, "truncated": True}

    monkeypatch.setattr(client, "artifact_chunk", artifact_chunk)
    with pytest.raises(KernelError, match="artifact download stalled: empty chunk before end of artifact"):
        client.download_artifact_to("run", "artifact", str(tmp_path / "downloaded"))
    assert offsets == [0, len(b"prefix")]


@pytest.mark.parametrize("local", [False], indirect=True)
def test_queued_cancel_and_invalid_input_have_real_outcomes(local):
    client, kernel = local
    # Stop execution before submission so cancellation tests the queued boundary.
    run = kernel.runtime.submit(
        __import__("openroad_platform_contracts").TaskSpec.from_dict(task("cancel"))
    )
    cancelled = client.cancel(run.run_id)["run"]
    RuntimeWorker(kernel.store, kernel.runtime).cycle()
    assert terminal(client, run.run_id)["status"] == "cancelled"
    assert cancelled["run_id"] == run.run_id
    with pytest.raises(KernelError) as error:
        client.submit({**task("invalid"), "plugin_id": "missing-plugin"})
    assert error.value.status == 400


def test_old_accounts_and_proxy_routes_are_removed(local):
    client, _ = local
    for route in ("/kernel/auth/session", "/apps", "/app/plan_executor/health"):
        with pytest.raises(KernelError) as error:
            client._call("GET", route)
        assert error.value.status == 404


def test_remote_bind_is_refused_and_worker_cli_needs_no_source_injection(tmp_path):
    base = [
        sys.executable,
        "-m",
        "openroad_platform_gateway",
        "--state-root",
        str(tmp_path / "state"),
        "--plugins-root",
        str(ROOT / "plugins"),
        "--admissions-root",
        str(ROOT / "admissions"),
    ]
    result = subprocess.run(
        [*base, "--host", "0.0.0.0"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 2 and "loopback" in result.stderr
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "openroad_platform_gateway.worker",
            *base[3:],
            "--once",
            "--quiet",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.splitlines()[-1])["advanced"] == 0


def test_missing_run_is_404_even_for_empty_catalog_endpoints(local):
    client, _ = local
    for method in (client.metrics, client.artifacts, client.resources, client.timeline):
        with pytest.raises(KernelError) as error:
            method("absent-run")
        assert error.value.status == 404


def test_adapter_context_cannot_be_spoofed_by_environment_resolver(tmp_path):
    from openroad_platform_contracts import PluginManifest, TaskSpec
    from openroad_platform_runtime import RuntimeStore, WorkflowRuntime

    script = tmp_path / "adapter.py"
    script.write_text("""import argparse, json, os
from pathlib import Path
p=argparse.ArgumentParser(); p.add_argument('--request'); p.add_argument('--result'); a=p.parse_args()
Path('scope.json').write_text(json.dumps({key:os.environ[key] for key in ('EXECUTION_RUN_ID','EXECUTION_ATTEMPT_ID','EXECUTION_TASK_ID')}))
Path(a.result).write_text(json.dumps({'schema_version':3, 'status':'succeeded', 'exit_code':0, 'started_at':'2026-10-08T00:00:00Z', 'ended_at':'2026-10-08T00:00:01Z', 'artifacts':[{'kind':'scope','path':'scope.json'}]}))
""")
    manifest = PluginManifest(
        plugin_id="scope-test",
        plugin_version="1",
        adapter_entry=(sys.executable, str(script)),
        capabilities=("scope",),
        supported_arch=("x86_64", "aarch64"),
        artifact_rules=(),
    )

    class Resolver:
        def resolve(self, *args, **kwargs):
            return manifest

    store = RuntimeStore(tmp_path / "runtime.db")
    runtime = WorkflowRuntime(
        store,
        Resolver(),
        workspace_root=tmp_path / "workspaces",
        environment_resolver=lambda run: {"EXECUTION_RUN_ID": "spoofed"},
    )
    try:
        run = runtime.submit(
            TaskSpec(
                task_id="immutable-task",
                project_id="test",
                design_id="chip",
                plugin_id="scope-test",
            )
        )
        runtime.execute_once(run.run_id)
        attempt = runtime.describe(run.run_id)["stages"][0]["attempts"][0]
        content = json.loads((Path(attempt["workspace"]) / "scope.json").read_text())
        assert content == {
            "EXECUTION_RUN_ID": run.run_id,
            "EXECUTION_ATTEMPT_ID": attempt["attempt_id"],
            "EXECUTION_TASK_ID": "immutable-task",
        }
    finally:
        store.close()
