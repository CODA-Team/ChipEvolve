"""Async client for the read-only frontend API."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

import httpx

JsonObject = dict[str, Any]
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled", "timed_out", "lost"})


class BffError(RuntimeError):
    status: int | None
    payload: JsonObject | None

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        payload: JsonObject | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.payload = payload


def _object(response: httpx.Response) -> JsonObject | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _check_status(response: httpx.Response) -> None:
    if response.is_success:
        return
    payload = _object(response)
    fields = payload or {}
    data = fields.get("data")
    upstream_error = data.get("error") if isinstance(data, dict) else None
    detail = fields.get("error") or upstream_error or fields.get("detail")
    status = fields.get("status")
    message = " · ".join(
        str(value)
        for value in (f"HTTP {response.status_code}", status, detail)
        if value
    )
    if missing := fields.get("missing"):
        message += f" · missing {', '.join(map(str, missing))}"
    raise BffError(message, status=response.status_code, payload=payload)


def _path(*parts: str) -> str:
    # Preserve dot segments so the BFF can reject them before URL normalization.
    return "/api/" + "/".join(
        part.replace(".", "%2E") if part in {".", ".."} else quote(part, safe="")
        for part in parts
    )


def _params(**values: str | int | None) -> dict[str, str | int]:
    return {key: value for key, value in values.items() if value is not None}


class BffClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"} if token else None,
            timeout=timeout,
            transport=transport,
            trust_env=False,
        )

    async def __aenter__(self) -> BffClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, **query: str | int | None) -> JsonObject:
        try:
            response = await self._http.get(path, params=_params(**query))
        except httpx.RequestError as error:
            raise BffError(f"BFF request failed ({type(error).__name__})") from error
        _check_status(response)
        payload = _object(response)
        if payload is None:
            raise BffError("Expected a JSON object", status=response.status_code)
        return payload

    async def health(self) -> JsonObject:
        return await self._get(_path("health"))

    async def designs(self) -> JsonObject:
        return await self._get(_path("designs"))

    async def experiments(
        self, design: str | None = None, include_summary: bool = True
    ) -> JsonObject:
        return await self._get(
            _path("experiments"),
            design=design,
            include_summary=1 if include_summary else None,
        )

    async def experiment_detail(self, design: str, key: str) -> JsonObject:
        return await self._get(_path("experiments", design, key))

    async def runs(
        self,
        design_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> JsonObject:
        return await self._get(
            _path("runs"),
            design_id=design_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def run_detail(self, run_id: str) -> JsonObject:
        return await self._get(_path("runs", run_id))

    async def run_logs(
        self,
        run_id: str,
        *,
        attempt_id: str | None = None,
        offset: int = 0,
        max_bytes: int = 65536,
    ) -> JsonObject:
        return await self._get(
            _path("runs", run_id, "logs"),
            attempt_id=attempt_id,
            offset=offset,
            max_bytes=max_bytes,
        )

    async def run_timeline(
        self, run_id: str, *, after_event_id: str | None = None, limit: int = 100
    ) -> JsonObject:
        return await self._get(
            _path("runs", run_id, "timeline"),
            after_event_id=after_event_id,
            limit=limit,
        )

    async def stream_run_events(
        self, run_id: str, *, poll_ms: int = 500, max_seconds: int = 30
    ) -> AsyncIterator[tuple[str, JsonObject]]:
        timeout = httpx.Timeout(self._http.timeout)
        if timeout.read is not None:
            timeout.read = max(timeout.read, min(300, max(1, max_seconds)) + 5)
        try:
            async with self._http.stream(
                "GET",
                _path("runs", run_id, "events"),
                params=_params(poll_ms=poll_ms, max_seconds=max_seconds),
                headers={"Accept": "text/event-stream"},
                timeout=timeout,
            ) as response:
                if not response.is_success:
                    await response.aread()
                    _check_status(response)
                response.encoding = "utf-8"
                name = "message"
                data: list[str] = []
                first_line = True
                async for line in response.aiter_lines():
                    if first_line:
                        line = line.removeprefix("\ufeff")
                        first_line = False
                    if not line:
                        if data:
                            try:
                                payload = json.loads("\n".join(data))
                            except ValueError as error:
                                raise BffError(
                                    "Invalid SSE JSON", status=response.status_code
                                ) from error
                            if not isinstance(payload, dict):
                                raise BffError(
                                    "Expected an SSE JSON object",
                                    status=response.status_code,
                                )
                            yield name or "message", payload
                        name, data = "message", []
                        continue
                    field, _, value = line.partition(":")
                    value = value.removeprefix(" ")
                    if field == "event":
                        name = value
                    elif field == "data":
                        data.append(value)
        except httpx.RequestError as error:
            raise BffError(f"BFF stream failed ({type(error).__name__})") from error

    async def snapshots(
        self, design_id: str | None = None, run_id: str | None = None
    ) -> JsonObject:
        return await self._get(_path("snapshots"), design_id=design_id, run_id=run_id)

    async def snapshot_summary(self, snapshot_id: str) -> JsonObject:
        return await self._get(_path("snapshots", snapshot_id, "summary"))

    async def snapshot_metrics(
        self, snapshot_id: str, *, limit: int = 100
    ) -> JsonObject:
        return await self._get(_path("snapshots", snapshot_id, "metrics"), limit=limit)

    async def snapshot_timing_paths(
        self, snapshot_id: str, *, check: str | None = None, limit: int = 50
    ) -> JsonObject:
        return await self._get(
            _path("snapshots", snapshot_id, "timing-paths"),
            check=check,
            limit=limit,
            sort="slack",
            order="worst",
        )

    async def snapshot_timing_path_points(
        self, snapshot_id: str, path_id: str, *, limit: int = 100
    ) -> JsonObject:
        return await self._get(
            _path("snapshots", snapshot_id, "timing-paths", path_id, "points"),
            limit=limit,
        )

    async def snapshot_routing_totals(self, snapshot_id: str) -> JsonObject:
        return await self._get(_path("snapshots", snapshot_id, "routing-totals"))
