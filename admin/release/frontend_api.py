"""Loopback read API shared by the ChipEvolve Web and TUI frontends."""

from __future__ import annotations

import argparse
import hmac
import json
import math
import socket
import time
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import IO, Any
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

JsonObject = dict[str, Any]
EventStream = Iterator[tuple[str, JsonObject]]
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out", "lost"}
LIFECYCLE_PATHS = (
    "jobs/*/lifecycle.json",
    "imports/*.json",
    "logic/jobs/*/lifecycle.json",
    "replay/jobs/*/lifecycle.json",
    "replay/imports/*.json",
    "published-facts-lifecycle.json",
)
LIFECYCLE_FIELDS = (
    "phase",
    "status",
    "state",
    "run_id",
    "reason",
    "waiting_for",
    "identity",
)
RESULT_FIELDS = (
    "schema_version",
    "kind",
    "design_id",
    "run_id",
    "physical_run_id",
    "objective_id",
    "condition_id",
    "execution_state",
    "delivery_state",
    "metrics",
    "route_drc",
    "snapshot_ids",
    "constraint_violations",
    "final_feasible",
    "native_search_completed",
    "evidence_only",
)
RUN_QUERIES = {
    "": {"design_id", "status", "project_id", "plugin_id", "limit", "offset"},
    "logs": {"attempt_id", "offset", "max_bytes"},
    "timeline": {"after_event_id", "limit"},
}
TIMELINE_LIMIT = 100
LOG_BYTES = 65536


class ApiError(Exception):
    def __init__(self, status: int, payload: JsonObject):
        super().__init__(status)
        self.status, self.payload = status, payload


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _segment(raw: str, *, encoded_slash: bool = False) -> str:
    value = unquote(raw)
    checked = value
    # Validate every decoding layer before forwarding the original encoding to DF.
    for _ in range(4):
        if (
            not checked
            or any(piece in {".", ".."} for piece in checked.split("/"))
            or (not encoded_slash and "/" in checked)
            or "\\" in checked
            or any(ord(char) < 32 or ord(char) == 127 for char in checked)
        ):
            break
        decoded = unquote(checked)
        if decoded == checked:
            return value
        checked = decoded
    raise ApiError(400, {"error": "invalid_path"})


def _finite_float(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("Non-finite number in JSON")
    return value


def _load_json(stream: IO[str] | IO[bytes]) -> Any:
    return json.load(stream, parse_float=_finite_float, parse_constant=_finite_float)


def _object(path: Path) -> JsonObject:
    with path.open(encoding="utf-8") as stream:
        value = _load_json(stream)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def _fields(value: JsonObject, names: tuple[str, ...]) -> JsonObject:
    return {name: value[name] for name in names if name in value}


def _local_file(path: Path, folder: Path) -> bool:
    return path.is_file() and path.resolve().is_relative_to(folder)


def _experiment(
    folder: Path, *, detail: bool, include_summary: bool = False
) -> JsonObject | None:
    request_path = next(
        (
            folder / name
            for name in ("request.json", "validation-request.json")
            if _local_file(folder / name, folder)
        ),
        None,
    )
    if request_path is None:
        return None
    request = _object(request_path)
    status_path, result_path, recovery_path, branch_path = (
        folder / name
        for name in (
            "status.json",
            "result.json",
            "delivery-recovery.json",
            "branch-outcomes.json",
        )
    )
    files = {request_path}
    files.update(
        path
        for path in (status_path, result_path, recovery_path, branch_path)
        if _local_file(path, folder)
    )
    status = _object(status_path) if status_path in files else {"status": "in_progress"}
    if result_path in files and recovery_path in files:
        recovery = _object(recovery_path)
        # Relative state_root was accepted by the CLI before this API existed.
        recovered_result = recovery.get("result")
        if (
            recovery.get("status") == "succeeded"
            and isinstance(recovered_result, str)
            and Path(recovered_result).resolve() == result_path
        ):
            if status_path not in files:
                status["status"] = "succeeded"
            status["delivery_recovered"] = True
    lifecycle = []
    for pattern in LIFECYCLE_PATHS:
        for path in sorted(folder.glob(pattern)):
            if not _local_file(path, folder):
                continue
            files.add(path)
            state = _object(path)
            if state.get("status") not in {"succeeded", "completed"}:
                lifecycle.append(
                    {
                        "receipt": path.relative_to(folder).as_posix(),
                        **_fields(state, LIFECYCLE_FIELDS),
                    }
                )
    row = {
        "design_id": folder.parent.name,
        "key": folder.name,
        "capability": request.get("capability", "validation"),
        "status": status,
        "has_result": result_path in files,
        "updated_at": datetime.fromtimestamp(
            max(p.stat().st_mtime for p in files), UTC
        ).isoformat(),
        "lifecycle": lifecycle,
    }
    if detail or include_summary:
        result = None
        if result_path in files:
            frame = _object(result_path)
            result = _fields(frame, RESULT_FIELDS)
            if isinstance(frame.get("candidate_results"), list):
                result["candidate_count"] = len(frame["candidate_results"])
        row["result"] = result
    if detail:
        row["request"] = request
        if branch_path in files:
            with branch_path.open(encoding="utf-8") as stream:
                row["branch_outcomes"] = _load_json(stream)
    return row


def _bounded_int(
    query: dict[str, str], name: str, default: int, low: int, high: int
) -> int:
    try:
        return min(high, max(low, int(query.get(name, default))))
    except ValueError as error:
        raise ApiError(400, {"error": f"invalid_{name}"}) from error


class FrontendBff:
    def __init__(self, deployment_path: str | Path):
        config = _object(Path(deployment_path))
        if config.get("schema_version") != "chip-evolve.local.v1":
            raise ValueError("Unsupported local deployment schema")
        self.experiments = Path(config["state_root"]).resolve() / "experiments"
        self.kernel_url = config["kernel_url"].rstrip("/")
        self.data_url = config["data_url"].rstrip("/")
        for url in (self.kernel_url, self.data_url):
            parsed = urlsplit(url)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("EF and DF require HTTP base URLs")
        self.designs = [
            {
                "design_id": design_id,
                **_fields(
                    design, ("nickname", "top", "platform", "corner", "clock_period_ns")
                ),
            }
            for design_id, design in sorted(config["designs"].items())
        ]
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def fetch(self, url: str, *, timeout: float = 5.0) -> tuple[int, JsonObject]:
        try:
            try:
                response = self.opener.open(url, timeout=timeout)
            except HTTPError as error:
                response = error
            with response:
                code = response.code
                payload = _load_json(response)
            if 400 <= code <= 599 and isinstance(payload, dict):
                raise ApiError(code, payload)
            if 200 <= code < 300 and isinstance(payload, dict):
                return code, payload
        except (OSError, HTTPException, ValueError):
            pass
        raise ApiError(502, {"error": "upstream_unavailable"})

    def _health(self) -> JsonObject:
        services = {}
        for service, url in (
            ("kernel", self.kernel_url + "/kernel/health"),
            ("data", self.data_url + "/health"),
        ):
            try:
                _, services[service] = self.fetch(url)
            except ApiError as error:
                services[service] = {
                    "status": "unavailable",
                    "http_status": error.status,
                }
        healthy = all(value.get("status") == "ok" for value in services.values())
        return {
            "service": "chipevolve-frontend-bff",
            "status": "ok" if healthy else "degraded",
            **services,
            "designs": self.designs,
        }

    def _experiment_dirs(self, root: Path) -> list[Path]:
        if root.is_symlink() or not root.is_dir():
            return []
        return sorted(p for p in root.iterdir() if not p.is_symlink() and p.is_dir())

    def get(self, target: str) -> tuple[int, JsonObject | EventStream]:
        try:
            return self._get(target)
        except ApiError as error:
            return error.status, error.payload
        except (OSError, ValueError):
            return 500, {"error": "experiment_state_unavailable"}

    def _get(self, target: str) -> tuple[int, JsonObject | EventStream]:
        try:
            parsed = urlsplit(target)
        except ValueError as error:
            raise ApiError(400, {"error": "invalid_path"}) from error
        if parsed.scheme or parsed.netloc or parsed.fragment:
            raise ApiError(400, {"error": "invalid_path"})
        path = parsed.path
        if path == "/api/health":
            return 200, self._health()
        if path == "/api/designs":
            try:
                _, catalog = self.fetch(self.data_url + "/designs")
            except ApiError:
                catalog = None
            return 200, {"designs": self.designs, "catalog": catalog}
        if path == "/api/experiments":
            query = dict(parse_qsl(parsed.query, keep_blank_values=True))
            design = query.get("design")
            include_summary = query.get("include_summary") in {"1", "true", "yes"}
            if design is not None:
                _segment(quote(design, safe=""))
            return 200, {
                "experiments": [
                    row
                    for root in self._experiment_dirs(self.experiments)
                    if design is None or root.name == design
                    for folder in self._experiment_dirs(root)
                    if (
                        row := _experiment(
                            folder, detail=False, include_summary=include_summary
                        )
                    )
                    is not None
                ]
            }
        if path.startswith("/api/experiments/"):
            parts = path.removeprefix("/api/experiments/").split("/")
            if len(parts) != 2:
                raise ApiError(400, {"error": "invalid_path"})
            design, key = (_segment(part) for part in parts)
            root = self.experiments / design
            folder = root / key
            if any(p.is_symlink() for p in (self.experiments, root, folder)):
                return 404, {"error": "not_found"}
            row = _experiment(folder, detail=True)
            return (200, row) if row is not None else (404, {"error": "not_found"})
        if path == "/api/snapshots" or path.startswith("/api/snapshots/"):
            for part in path.split("/")[3:]:
                _segment(part, encoded_slash=True)
            # DF selectors may include encoded slashes. Preserve path and query bytes.
            return self.fetch(self.data_url + target.removeprefix("/api"))
        if path == "/api/runs" or path.startswith("/api/runs/"):
            return self._runs(path, parsed.query)
        return 404, {"error": "not_found"}

    def _runs(self, path: str, raw_query: str) -> tuple[int, JsonObject | EventStream]:
        parts = path.split("/")[3:]
        url = self.kernel_url + "/kernel/runs"
        action = ""
        if parts:
            url += "/" + quote(_segment(parts[0]), safe="")
        if len(parts) == 2:
            action = parts[1]
            if action == "events":
                query = dict(parse_qsl(raw_query, keep_blank_values=True))
                poll = _bounded_int(query, "poll_ms", 500, 100, 5000) / 1000
                duration = _bounded_int(query, "max_seconds", 30, 1, 300)
                deadline = time.monotonic() + duration
                _, payload = self.fetch(url, timeout=min(5.0, duration))
                return 200, self._events(url, payload, poll, deadline)
            if action not in {"logs", "timeline"}:
                return 404, {"error": "not_found"}
            url += "/" + action
        if len(parts) > 2:
            return 404, {"error": "not_found"}
        fields = RUN_QUERIES[action] if action or not parts else set()
        query = urlencode(
            [
                (k, v)
                for k, v in parse_qsl(raw_query, keep_blank_values=True)
                if k in fields
            ]
        )
        return self.fetch(url + ("?" + query if query else ""))

    def _events(
        self, url: str, payload: JsonObject, poll: float, deadline: float
    ) -> EventStream:
        def fetch(path: str, **query: Any) -> JsonObject:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            _, value = self.fetch(
                path + ("?" + urlencode(query) if query else ""),
                timeout=min(5.0, remaining),
            )
            return value

        previous = None
        cursor = {}
        offsets: dict[str, int] = {}
        status = None
        done = {"reason": "timeout"}
        try:
            while True:
                run = payload["run"]
                status = run["status"]
                if run != previous:
                    yield "status", payload
                    previous = run
                timeline = fetch(url + "/timeline", limit=TIMELINE_LIMIT, **cursor)
                events = timeline["timeline"]
                if events:
                    cursor = {"after_event_id": events[-1]["event_id"]}
                    yield "timeline", timeline
                backlog = len(events) == TIMELINE_LIMIT
                for stage in run.get("stages", []):
                    for attempt in stage["attempts"]:
                        attempt_id = attempt["attempt_id"]
                        offset = offsets.get(attempt_id, 0)
                        page = fetch(
                            url + "/logs",
                            attempt_id=attempt_id,
                            offset=offset,
                            max_bytes=LOG_BYTES,
                        )
                        log = page["logs"]
                        next_offset = log["next_offset"]
                        if next_offset > offset:
                            offsets[attempt_id] = next_offset
                            backlog |= log["truncated"]
                            yield "log", page
                if status in TERMINAL and not backlog:
                    done = {"reason": "terminal"}
                    break
                if status not in TERMINAL:
                    time.sleep(max(0, min(poll, deadline - time.monotonic())))
                    payload = fetch(url)
        except TimeoutError:
            pass
        except ApiError as error:
            if time.monotonic() < deadline:
                done = {"reason": "upstream_error", "http_status": error.status}
        except (KeyError, TypeError, ValueError):
            done = {"reason": "upstream_error", "http_status": 502}
        yield "done", {**done, "status": status}


class FrontendHandler(BaseHTTPRequestHandler):
    timeout = 30.0
    server: FrontendServer

    def _cors(self) -> None:
        origin = self.headers.get("Origin")
        if origin and origin in self.server.cors_origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers", "Content-Type, Authorization"
            )
            self.send_header("Vary", "Origin")

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._cors()
        self.end_headers()

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        if self.command == "OPTIONS":
            return True
        token = self.server.token
        scheme, _, supplied = self.headers.get("Authorization", "").partition(" ")
        if token is not None and (
            scheme.lower() != "bearer"
            or not hmac.compare_digest(supplied.encode(), token)
        ):
            self._json(401, {"error": "unauthorized"})
            return False
        if self.command != "GET":
            self._json(405, {"error": "method_not_allowed"})
            return False
        return True

    def do_GET(self) -> None:
        code, payload = self.server.bff.get(self.path)
        try:
            if isinstance(payload, dict):
                self._json(code, payload)
            else:
                self._stream(payload)
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def _json(self, code: int, payload: JsonObject) -> None:
        body = json.dumps(payload, allow_nan=False).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if code == 405:
            self.send_header("Allow", "GET, OPTIONS")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _stream(self, events: EventStream) -> None:
        self.connection.settimeout(330.0)
        self.close_connection = True
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for event, data in events:
            self.wfile.write(
                f"event: {event}\ndata: {json.dumps(data, allow_nan=False)}\n\n".encode()
            )
            self.wfile.flush()


class FrontendServer(ThreadingHTTPServer):
    def __init__(
        self,
        address: tuple[str, int],
        bff: FrontendBff,
        cors_origins: Iterable[str],
        token: str | None,
    ):
        self.bff = bff
        self.cors_origins = frozenset(cors_origins)
        self.token = token.encode() if token is not None else None
        if address[0] == "::1":
            self.address_family = socket.AF_INET6
        super().__init__(address, FrontendHandler)


def create_server(
    deployment_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    cors_origins: Iterable[str] = (),
    token: str | None = None,
) -> FrontendServer:
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("The frontend API must bind to a loopback address")
    address = ("127.0.0.1" if host == "localhost" else host, port)
    return FrontendServer(address, FrontendBff(deployment_path), cors_origins, token)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument(
        "--host", choices=("127.0.0.1", "::1", "localhost"), default="127.0.0.1"
    )
    parser.add_argument("--port", type=int, default=18930)
    parser.add_argument("--cors-origin", action="append", default=[])
    parser.add_argument("--token")
    args = parser.parse_args()
    with create_server(
        args.config,
        host=args.host,
        port=args.port,
        cors_origins=args.cors_origin,
        token=args.token,
    ) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
