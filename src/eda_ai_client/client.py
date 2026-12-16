"""Read-only client for the EDA-AI Data Interface.

Standard library only.  It talks to the deployed Data Foundation over HTTP and
imports nothing from this repository's applications, so a partner can vendor or
install it without knowing how the service is built.

The tool surface follows CONTRACT.md v0.2.  Two rules from that document shape
every method here:

* a missing fact is never a silent empty value - the service reports a
  ``status`` and a ``missing`` list, and this client passes them through
  unchanged rather than flattening them into ``None``;
* evidence references are returned as-is, so a caller can follow them back to
  the raw artifact bytes through :meth:`EdaAiClient.artifact_bytes`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = ["EdaAiClient", "EdaAiError", "DEFAULT_DATA_URL"]

DEFAULT_DATA_URL = "http://127.0.0.1:18924"


class EdaAiError(RuntimeError):
    """The service rejected a query, or answered with something unusable."""

    def __init__(self, message: str, *, status: int | None = None, payload: Any = None):
        super().__init__(message)
        self.status = status
        self.payload = payload


@dataclass
class EdaAiClient:
    """Deterministic EDA facts, through the public service boundary.

    ``data_url`` serves facts (CONTRACT tools 1-12).  ``kernel_url`` is the
    execution foundation, and is only needed for ``list_runs``,
    ``list_artifacts``, ``artifact_bytes`` and ``materialize_artifact`` - a caller that only wants design
    facts can leave it unset.
    """

    data_url: str = DEFAULT_DATA_URL
    kernel_url: str | None = None
    timeout: float = 60.0

    def __post_init__(self) -> None:
        for name, value in (("data_url", self.data_url), ("kernel_url", self.kernel_url)):
            if value is not None and not str(value).startswith(("http://", "https://")):
                raise ValueError(f"{name} must be http(s)")
        self.data_url = self.data_url.rstrip("/")
        self.kernel_url = self.kernel_url.rstrip("/") if self.kernel_url else None

    # ------------------------------------------------------------------ health

    def health(self) -> dict[str, Any]:
        """Liveness of the data service."""
        return self._get(self.data_url, "/health")

    def facts(self, snapshot_id: str, task: str, *, receipt: str | None = None,
              **options: Any) -> dict[str, Any]:
        """Fetch one complete, verified fact packet. A receipt pins a replay."""
        from .facts import selectors, verify_facts

        if not isinstance(snapshot_id, str) or not snapshot_id.strip():
            raise ValueError("snapshot_id is required")
        query = selectors(task, options)
        result = self._get(self.data_url, f"/snapshots/{_segment(snapshot_id)}/facts",
                           {**query, "detail": "full"})
        verify_facts(result, snapshot_id, query, receipt=receipt)
        return result

    def read_query(self, path: str, *, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
        """Read a documented service extension through the same wire contract.

        This escape hatch is transport only: DF validates query semantics,
        scope, units, paging and evidence. It never accepts an external URL.
        """
        parsed = urllib.parse.urlsplit(path)
        if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or not path.startswith('/'):
            raise ValueError("read_query path must be an absolute local HTTP path without query or fragment")
        return self._get(self.data_url, path, parameters)

    def read_batch(self, requests: list[str], *, bindings: dict[str, Any] | None = None) -> dict[str, Any]:
        """Ordered public read batch; no member can create an EDA analysis."""
        payload = {"requests": requests, "bindings": bindings or {}}
        return self._post("/query", payload)

    def create_analysis(self, snapshot_id: str, operation: str,
                        options: dict[str, Any]) -> dict[str, Any]:
        """Explicitly create an analysis; reads never call this method.

        DF owns the semantics and Toolkit/EF own native execution. This SDK
        performs transport only, preserving the complete response envelope.
        """
        if operation not in {"net-inventory", "analysis-setup", "timing-overview",
                             "pin-engineering", "pin-inventory", "instance-power", "timing-gaps",
                             "compare-inventory"}:
            raise ValueError("unknown public analysis operation")
        path = "/snapshots/" + _segment(snapshot_id) + "/analyses/" + operation
        if operation in ("instance-power", "pin-engineering") and "request_id" not in options:
            return self._post(path, options, timeout=max(self.timeout, 135.0))
        return self._post(path, options)

    def submit_instance_power(self, snapshot_id: str, *, name: str, request_id: str,
                              scene: str | None = None) -> dict[str, str]:
        """Submit once. Persist request_id before the POST and reuse it on transport failure."""
        from .native_tickets import native_request, submitted
        options = native_request(snapshot_id, name, request_id, scene)
        packet = self.create_analysis(snapshot_id, "instance-power", options)
        return submitted(packet, snapshot_id, options)

    def resume_instance_power(self, ticket: dict[str, str], *,
                              wait_seconds: int = 0) -> dict[str, Any]:
        """Only poll this ticket. An incomplete or failed job never yields power."""
        from .power import power_answer
        from .native_tickets import native_query
        sid, query = native_query(ticket, wait_seconds)
        packet = self._get(self.data_url, "/snapshots/" + _segment(sid)
                           + "/analyses/instance-power", query,
                           timeout=max(self.timeout, wait_seconds + 15.0))
        return power_answer(ticket, packet)

    def submit_pin_geometry(self, snapshot_id: str, *, name: str, object_id: str,
                            request_id: str) -> dict[str, str]:
        """One connected macro ITerm. Reuse the request ID if the POST reply is lost."""
        from .native_tickets import native_request, submitted
        if not isinstance(object_id, str) or not re.fullmatch("iterm:[1-9][0-9]*", object_id):
            raise ValueError("expected an original ITerm ID")
        options = native_request(snapshot_id, name, request_id, None)
        options["object_id"] = object_id
        packet = self.create_analysis(snapshot_id, "pin-engineering", options)
        return submitted(packet, snapshot_id, options, pin=True)

    def resume_pin_geometry(self, ticket: dict[str, str], *,
                            wait_seconds: int = 0) -> dict[str, Any]:
        """Recover the native getter result by GET only."""
        from .native_tickets import native_query
        from .pin_geometry import pin_answer
        sid, query = native_query(ticket, wait_seconds, pin=True)
        packet = self._get(self.data_url, "/snapshots/" + _segment(sid)
                           + "/analyses/pin-engineering", query,
                           timeout=max(self.timeout, wait_seconds + 15.0))
        return pin_answer(ticket, packet)

    def submit_endpoint(self, snapshot_id: str, *, to_pin: str) -> dict[str, Any]:
        """Explicit effect. Retain the ticket and resume this run after a timeout."""
        if not isinstance(to_pin, str) or not to_pin.strip() or len(to_pin) > 4096:
            raise ValueError("expected a native endpoint name")
        ticket = self._post("/snapshots/" + _segment(snapshot_id) + "/timing-queries",
                            {"to_pin": to_pin, "path_count": 20, "endpoint_path_count": 1})
        if (ticket.get("parent_snapshot_id") != snapshot_id or not ticket.get("snapshot_id")
                or not (ticket.get("run") or {}).get("run_id")):
            raise EdaAiError("unexpected timing submission receipt")
        return ticket

    def resume_endpoint(self, ticket: dict[str, Any], *, wait_seconds: int = 0,
                        import_result: bool = False) -> dict[str, Any]:
        """Poll once. Import only this successful run when explicitly requested."""
        if type(wait_seconds) is not int or not 0 <= wait_seconds <= 120:
            raise ValueError("wait_seconds must be an integer from 0 to 120")
        if type(import_result) is not bool:
            raise ValueError("import_result must be boolean")
        run = ticket["run"]["run_id"]
        sid = ticket["snapshot_id"]
        path = "/timing-queries/" + _segment(run)
        started = time.monotonic()
        packet = self._get(self.data_url, path, {"wait_seconds": wait_seconds},
                           timeout=max(self.timeout, wait_seconds + 15.0))
        status = packet.get("data")
        if (packet.get("contract_version") != "0.2" or packet.get("status") != "available"
                or packet.get("missing") != [] or packet.get("scope") != {"run_id": run}
                or not isinstance(status, dict) or not isinstance(status.get("status"), str)
                or not isinstance(status.get("snapshot_ids"), list)):
            raise EdaAiError("invalid timing status receipt")
        if status.get("run_id") != run:
            raise EdaAiError("timing run mismatch")
        if ticket.get("directed") and (status.get("task_id") != sid
                or status.get("parent_snapshot_id") != ticket["parent_snapshot_id"]):
            raise EdaAiError("directed timing job identity mismatch")
        if status.get("status") == "succeeded":
            if not status.get("snapshot_ids") and import_result:
                if ticket.get("directed"):
                    remaining = max(0, wait_seconds - int(time.monotonic() - started))
                    body = dict(snapshot_id=sid, parent_snapshot_id=ticket["parent_snapshot_id"],
                                wait_seconds=remaining)
                    status = self._post(path + "/import", body, timeout=max(self.timeout, remaining + 15.0))
                    if (status.get("run_id") != run or status.get("status") != "succeeded"
                            or status.get("task_id") != sid
                            or status.get("parent_snapshot_id") != ticket["parent_snapshot_id"]):
                        raise EdaAiError("unexpected directed timing import")
                    if status.get("import_status") == "waiting_for_writer" and status.get("snapshot_ids") == []:
                        return status
                else:
                    status = self._post(path + "/import", {})
            if (status.get("run_id") != run or status.get("status") != "succeeded"
                    or status.get("snapshot_ids") not in ([[sid]] if import_result else [[], [sid]])):
                raise EdaAiError("timing result mismatch")
        return status

    def create_native_query(self, snapshot_id: str, options: dict[str, Any]) -> dict[str, Any]:
        """Submit an explicit native query using fixed snapshot inputs."""
        return self._post("/snapshots/" + _segment(snapshot_id) + "/native-queries", options)

    def get_native_query(self, run_id: str, *, offset: int = 0,
                         max_bytes: int = 8192, wait_seconds: float = 0) -> dict[str, Any]:
        """Read/wait for a previously submitted query; does not submit work."""
        wait = float(wait_seconds)
        return self._get(self.data_url, "/native-queries/" + _segment(run_id),
                         {"offset": offset, "max_bytes": max_bytes,
                          "wait_seconds": int(wait) if wait.is_integer() else wait_seconds},
                         timeout=max(self.timeout, wait + 15.0))

    def _post(self, path: str, payload: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
        body = json.dumps(payload).encode()
        request = urllib.request.Request(self.data_url + path, data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"})
        return _json_object(self._request_bytes(request, self.timeout if timeout is None else timeout))

    # ------------------------------------------------------- tool 1: designs

    def list_designs(self) -> dict[str, Any]:
        """Authoritative design catalog; preserve the service envelope."""
        return self._get(self.data_url, "/designs")

    def resolve_scope(self, *, snapshot_id: str | None = None,
                      design_id: str | None = None, revision_id: str | None = None,
                      run_id: str | None = None, stage: str | None = None,
                      origin: str = "flow") -> dict[str, Any]:
        """Resolve exactly one immutable snapshot, or return candidates."""
        return self._get(self.data_url, "/scope", {
            "snapshot_id": snapshot_id, "design_id": design_id,
            "revision_id": revision_id, "run_id": run_id, "stage": stage,
            "origin": origin})

    def list_runs(self, *, design_id: str | None = None,
                  status: str | None = None, limit: int = 100,
                  offset: int = 0) -> list[dict[str, Any]]:
        """Execution catalog, filtered and paginated by its owning service.

        Stage snapshots are discovered through get_run_summary/resolve_scope.
        """
        self._require_kernel("list_runs")
        return self._get(self.kernel_url, "/kernel/runs", {
            "design_id": design_id, "status": status,
            "limit": limit, "offset": offset})["runs"]

    # ---------------------------------------------------- tool 3: run summary

    def get_run_summary(self, run_id: str) -> dict[str, Any]:
        """Every indexed stage snapshot of one run, with record counts."""
        return self._get(self.data_url, f"/runs/{_segment(run_id)}/summary")

    # -------------------------------------------------- tool 4: stage summary

    def get_stage_summary(self, snapshot_id: str) -> dict[str, Any]:
        """One immutable fact boundary: counts, coverage and source artifacts."""
        return self._get(self.data_url, f"/snapshots/{_segment(snapshot_id)}/summary")

    # ----------------------------------------------------- tool 5: artifacts

    def list_artifacts(self, run_id: str, *, kind: str | None = None) -> list[dict[str, Any]]:
        """Registered raw artifacts of one run.  Needs ``kernel_url``."""
        self._require_kernel("list_artifacts")
        return self._get(self.kernel_url, f"/kernel/runs/{_segment(run_id)}/artifacts",
                         {"kind": kind})["artifacts"]

    # ------------------------------------------------------- tool 6: metrics

    def get_metrics(self, *, run_id: str | None = None, snapshot_id: str | None = None,
                    stage: str | None = None, name: str | None = None,
                    names: str | None = None, fields: str | None = None,
                    include_raw: bool = False, limit: int = 100,
                    offset: int = 0) -> dict[str, Any]:
        """Canonical metrics, with ownership/scoping enforced by the service."""
        if run_id is None and snapshot_id is None:
            raise ValueError("get_metrics needs run_id or snapshot_id")
        path = (f"/snapshots/{_segment(snapshot_id)}/metrics" if snapshot_id is not None
                else f"/runs/{_segment(run_id)}/metrics")
        return self._get(self.data_url, path, {
            "run_id": run_id if snapshot_id is not None else None,
            "stage": stage, "name": name, "limit": limit, "offset": offset,
            "names": names, "fields": fields, "include_raw": 1 if include_raw else None})

    # -------------------------------------------------- tool 7: timing paths

    def get_timing_paths(self, snapshot_id: str, *, check: str | None = None,
                         sort: str | None = None, order: str = "worst",
                         limit: int = 100, offset: int = 0,
                         detail: str = "summary", fields: str | None = None) -> dict[str, Any]:
        """Timing path summaries; ``check`` filters setup/hold on the server.

        Filtering here instead used to break the pagination envelope: the count
        still described the unfiltered page, so ``check="hold"`` could report
        ``count=10, returned=0, truncated=true``.
        """
        params = {"limit": limit, "offset": offset, "check": check,
                  "sort": sort, "order": order, "detail": detail, "fields": fields}
        return self._get(self.data_url,
                         f"/snapshots/{_segment(snapshot_id)}/timing-paths",
                         {key: value for key, value in params.items()
                          if value is not None})

    # ------------------------------------------------ tool 8: one timing path

    def get_timing_path(self, snapshot_id: str, path_id: str,
                        *, include: str = "summary",
                        detail: str = "summary",
                        relation_limit: int = 200) -> dict[str, Any]:
        """One path.  ``include`` is ``summary``, ``points`` or ``context``.

        ``summary`` returns the path record; ``points`` returns the ordered
        points envelope for it; ``context`` returns the compiled path context
        with its objects, physical facts and evidence.
        """
        if include not in {"summary", "points", "context"}:
            raise ValueError("include must be summary, points or context")
        base = f"/snapshots/{_segment(snapshot_id)}/timing-paths/{_segment(path_id)}"
        if include == "summary":
            return self._get(self.data_url, base)
        if include == "points":
            return self._get(self.data_url, f"{base}/points")
        return self._get(self.data_url, f"{base}/context",
                         {"detail": detail, "relation_limit": relation_limit})

    # ----------------------------------------------------- tool 9: instances

    def get_timing_points(self, snapshot_id: str, *, path_id: str | None = None,
                          sort: str | None = None, order: str = "worst",
                          limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Timing points across the snapshot, rankable by slew or arrival.

        Points used to be reachable only through their path, so "the worst slew in
        the design" cost every point of every path.
        """
        params = {"limit": limit, "offset": offset, "order": order}
        if path_id:
            params["path_id"] = path_id
        if sort:
            params["sort"] = sort
        return self._get(self.data_url,
                         f"/snapshots/{_segment(snapshot_id)}/timing-points", params)

    def get_object_context(self, snapshot_id: str, *, kind: str,
                           name: str | None = None, object_id: str | None = None,
                           detail: str = "summary", relation_limit: int = 200) -> dict[str, Any]:
        """Exact name or explicit ID; resolution and ambiguity belong to the service."""
        return self._get(self.data_url, f"/snapshots/{_segment(snapshot_id)}/resolve-object",
                         {"kind": kind, "name": name, "object_id": object_id,
                          "detail": detail, "relation_limit": relation_limit})

    def get_instance(self, snapshot_id: str, name: str, *,
                     detail: str = "summary", relation_limit: int = 200) -> dict[str, Any]:
        """Instance context in the standard service envelope."""
        return self.get_object_context(snapshot_id, kind="instance", name=name,
                                       detail=detail, relation_limit=relation_limit)

    def get_net_context(self, snapshot_id: str, net: str, *, by: str = "name",
                        detail: str = "summary", relation_limit: int = 200) -> dict[str, Any]:
        """Net context; choose by=name or by=object_id explicitly."""
        if by not in {"name", "object_id"}:
            raise ValueError("by must be name or object_id")
        return self.get_object_context(snapshot_id, kind="net",
                                       **{by: net}, detail=detail,
                                       relation_limit=relation_limit)

    # --------------------------------------------- tool 11: physical context

    def get_physical_context(self, snapshot_id: str, object_id: str) -> dict[str, Any]:
        """Location, bbox, geometry and routing for one object."""
        return self._get(self.data_url,
                         f"/snapshots/{_segment(snapshot_id)}/physical/{_segment(object_id)}")

    def query_objects(self, snapshot_id: str, **filters: str | int | float | bool) -> dict[str, Any]:
        """Public discovery filters; scope, complete counts and paging belong to DF."""
        return self._get(self.data_url, f"/snapshots/{_segment(snapshot_id)}/objects", filters)

    def get_relationships(self, snapshot_id: str, object_id: str, *, kind: str,
                          limit: int = 200, offset: int = 0) -> dict[str, Any]:
        """Explicit relations and endpoint identities, with complete page counts."""
        return self._get(self.data_url,
                         f"/snapshots/{_segment(snapshot_id)}/objects/{_segment(object_id)}/relationships",
                         {"kind": kind, "limit": limit, "offset": offset})

    def get_net_engineering(self, snapshot_id: str, net: str, *,
                            limit: int = 200, offset: int = 0) -> dict[str, Any]:
        """Native load/driver counts and explicit connectivity coverage."""
        return self._get(self.data_url,
                         f"/snapshots/{_segment(snapshot_id)}/nets/{_segment(net)}/engineering",
                         {"limit": limit, "offset": offset})

    def get_path_engineering(self, snapshot_id: str, path_id: str,
                             **options: str | int) -> dict[str, Any]:
        """Path joins and increments are deterministic data-layer operations."""
        return self._get(self.data_url,
                         f"/snapshots/{_segment(snapshot_id)}/timing-paths/{_segment(path_id)}/engineering",
                         options)

    # ---------------------------------------------------- tool 12: evidence

    def get_evidence(self, snapshot_id: str, *, record_type: str | None = None,
                     record_id: str | None = None, artifact_id: str | None = None,
                     limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Source locations behind the indexed facts.

        With ``record_type`` and ``record_id`` it returns that record's own
        evidence; otherwise it returns one page of the snapshot's evidence
        index, optionally filtered by ``artifact_id``.  The index is large, so
        the service streams it and reports ``count: None`` with
        ``count_status: "unavailable"`` when the total was not computed.
        """
        if record_type and record_id:
            return self._get(self.data_url,
                             f"/snapshots/{_segment(snapshot_id)}/records/"
                             f"{_segment(record_type)}/{_segment(record_id)}/evidence")
        # `record_type` used to be dropped here unless `record_id` came with it, so
        # a caller asking for one type silently got one page of the whole index.
        return self._get(self.data_url, f"/snapshots/{_segment(snapshot_id)}/evidence",
                         {"artifact_id": artifact_id, "record_type": record_type,
                          "limit": limit, "offset": offset})

    def read_evidence(self, snapshot_id: str, record_type: str,
                      record_id: str) -> dict[str, Any]:
        """The raw fragment each evidence reference names, not the whole artifact.

        Whole-artifact download is capped at 4 MiB and a fact rarely needs a whole
        file, so this returns the slice - a timing check by path index, a timing
        point by index and ordinal, a mapping row by pin name - together with the
        artifact identity and hash it came from.  A source that cannot be sliced
        answers `unavailable` with the reason rather than something else.
        """
        return self._get(self.data_url,
                         f"/snapshots/{_segment(snapshot_id)}/records/"
                         f"{_segment(record_type)}/{_segment(record_id)}/fragments")

    # ------------------------------------------------------------- raw bytes

    def artifact_bytes(self, run_id: str, artifact_id: str) -> bytes:
        """The original artifact bytes an evidence reference points at.

        Not part of the twelve tools: this reads the execution foundation, and
        the caller should verify the ``sha256`` from the evidence entry.
        """
        self._require_kernel("artifact_bytes")
        return self._get_bytes(self.kernel_url,
                               f"/kernel/runs/{_segment(run_id)}/artifacts/"
                               f"{_segment(artifact_id)}/download")

    def materialize_artifact(self, run_id: str, artifact_id: str, destination: Path | str,
                             *, chunk_size: int = 256 * 1024) -> dict[str, Any]:
        """Stream a registered artifact to disk and publish it after verification."""
        self._require_kernel("materialize_artifact")
        if type(chunk_size) is not int or chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer")
        # The kernel's chunk endpoint accepts at most 64 KiB per request.
        request_size = min(chunk_size, 64 * 1024)
        path = f"/kernel/runs/{_segment(run_id)}/artifacts/{_segment(artifact_id)}/chunk"
        destination = Path(destination)
        digest = hashlib.sha256()
        offset = 0
        expected = None
        output = tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".artifact-", delete=False)
        temporary = Path(output.name)
        try:
            with output:
                while True:
                    page = self._get(self.kernel_url, path, {"offset": offset, "max_bytes": request_size})
                    try:
                        data = base64.b64decode(page["data_base64"], validate=True)
                        size, sha256, truncated = page["size_bytes"], page["sha256"], page["truncated"]
                    except (KeyError, TypeError, ValueError) as exc:
                        raise EdaAiError("service returned an invalid artifact chunk") from exc
                    if truncated and not data:
                        raise EdaAiError("artifact download stalled: empty chunk before end of artifact")
                    metadata = (size, sha256)
                    if expected is None:
                        expected = metadata
                    if metadata != expected:
                        raise EdaAiError("artifact metadata changed during download")
                    output.write(data)
                    digest.update(data)
                    offset += len(data)
                    if not truncated:
                        break
            measured = digest.hexdigest()
            if type(size) is not int or offset != size:
                raise EdaAiError("downloaded artifact failed size verification")
            if measured != sha256:
                raise EdaAiError("downloaded artifact failed SHA-256 verification")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return {"path": str(destination), "size_bytes": offset, "sha256": measured}

    # ------------------------------------------------------------------ plumbing

    def _require_kernel(self, tool: str) -> None:
        if not self.kernel_url:
            raise EdaAiError(
                f"{tool} reads the execution foundation; construct the client with "
                "kernel_url to use it")

    def _get(self, base: str, path: str,
             params: dict[str, Any] | None = None, *, timeout: float | None = None) -> dict[str, Any]:
        return _json_object(self._get_bytes(base, path, params, timeout=timeout))

    def _get_bytes(self, base: str, path: str,
                   params: dict[str, Any] | None = None, *, timeout: float | None = None) -> bytes:
        url = base + path
        if params:
            query = urllib.parse.urlencode({key: value for key, value in params.items()
                                            if value is not None})
            if query:
                url = f"{url}?{query}"
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        return self._request_bytes(request, self.timeout if timeout is None else timeout)

    @staticmethod
    def _request_bytes(request: urllib.request.Request, timeout: float) -> bytes:
        url = request.full_url
        host = urllib.parse.urlsplit(url).hostname
        opener = (urllib.request.build_opener(urllib.request.ProxyHandler({}))
                  if host in {"localhost", "127.0.0.1", "::1"} else urllib.request.build_opener())
        try:
            try:
                with opener.open(request, timeout=timeout) as response:
                    return response.read()
            except urllib.error.HTTPError as exc:
                with exc:
                    body = exc.read()
                try:
                    payload = json.loads(body)
                except (ValueError, UnicodeError):
                    payload = None
                detail = body.decode("utf-8", errors="replace")[:500]
                raise EdaAiError(f"HTTP {exc.code} from {url}: {detail}",
                                 status=exc.code, payload=payload) from exc
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, TimeoutError):
                    raise exc.reason from exc
                raise EdaAiError(f"cannot reach {url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise EdaAiError(f"request timed out for {url}") from exc

    def close(self) -> None:  # pragma: no cover - symmetry for context managers
        """No persistent connection is held; provided for ``with`` symmetry."""

    def __enter__(self) -> "EdaAiClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def _segment(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def _json_object(body: bytes) -> dict[str, Any]:
    try:
        result = json.loads(body)
    except (ValueError, UnicodeError) as exc:
        raise EdaAiError("service returned invalid JSON") from exc
    if not isinstance(result, dict):
        raise EdaAiError("service response must be a JSON object")
    return result
