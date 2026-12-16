"""HTTP boundary for deterministic design-data queries."""

from __future__ import annotations

import json
import threading
import urllib.parse
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from eda_toolkits.inputs import SnapshotExecutionClient
from openroad_platform_client import (KernelClient, KernelError, KernelUnavailable,
                                      LocalFirstKernelClient)
from openroad_platform_contracts import ContractError

from .artifacts import (DEFAULT_NATIVE_ROOT, artifact_manifest, native_files,
                        violations, native_excerpt, run_inventory)
from .bundle import import_ready_bundles, import_bundle
from .ingest import load_finite_json
from .context import net_context, object_context, timing_path_context
from .catalog import design_catalog, resolve_scope, named_context, snapshot_metrics
from .metric_queries import compare_metric
from .discovery import list_objects, timing_context, routing_summary
from .parasitics import net_parasitics
from .engineering import (object_statistics, path_engineering, timing_overview,
                          routing_totals, instance_engineering, net_engineering, compare_inventory)
from .constraints import constraint_context
from .congestion import congestion_grid
from .resolved_timing import resolved_timing_overview
from .timing_facts import timing_fact_snapshot
from .source_metadata import source_metadata
from .api_help import api_help
from .excerpts import excerpt_view
from .pin_geometry import pin_engineering
from .pin_inventory import pin_inventory
from .instance_pair import instance_pair
from .native_inventory import net_inventory
from .analysis_setup import analysis_setup
from .evidence import object_provenance
from .clock_paths import clock_paths
from .path_endpoints import path_endpoints
from .batch_reads import read_batch
from .facts import facts, parse_parameters
from .source_search import search_source
from .source_json import source_json
from .timing_reports import timing_report_paths
from .global_routing import global_route_summary
from .native_queries import submit_native_query, native_query_result
from .instance_power import instance_power
from .timing_gap_jobs import submit_gaps, gap_result
from .pin_jobs import submit_pin, pin_result
from .power_jobs import submit_power, power_result
from .timing_queries import (import_directed, submit_timing_query, timing_query_execution,
                             timing_query_snapshots, timing_query_status)
from .identity import snapshot_identity, is_query_snapshot
from .metadata import metadata_view, placement_geometry, recovery_path
from .envelope import envelope, error_envelope, tool_name_for
from .queries import (
    compare_timing_path,
    list_evidence,
    read_evidence,
    list_metrics_for_run,
    list_observations,
    list_timing_paths,
    list_timing_points,
    path_nets,
    path_points,
    timing_path,
)
from . import source_fingerprint
from .connections import ReadPool
from .relationships import object_relationships
from .repository import DataStore

#: Captured when this module is imported - i.e. from the source the process
#: actually loaded.  Computing it per request would hash whatever is on disk at
#: that moment, which always matches and therefore detects nothing.
STARTUP_FINGERPRINT = source_fingerprint()


def _routing_limit(query: dict[str, str]) -> int | None:
    """`routing_limit=0` means every shape; absent means the default page."""
    raw = query.get("routing_limit")
    if raw is None:
        return None
    value = int(raw)
    if value < 0:
        raise ValueError("routing_limit must be >= 0")
    return value


def _routing_offset(query: dict[str, str]) -> int:
    raw = query.get("routing_offset", "0")
    value = int(raw)
    if value < 0:
        raise ValueError("routing_offset must be >= 0")
    return value


class Handler(BaseHTTPRequestHandler):
    server_version = "design-data-foundation/0.1"
    timeout = 30.0
    cors_origins: tuple[str, ...] = ()
    store: DataStore
    execution_client: KernelClient | None = None
    archive_client: KernelClient | None = None
    auto_import: bool = False
    #: The flow tree this run's own reports and results were written to.  Only
    #: used for facts no bundle carries; see artifacts.py.
    native_root: Path = DEFAULT_NATIVE_ROOT
    #: Writes still take a lock; reads do not, because each request thread reads
    #: through its own read-only connection (see connections.ReadPool).  The lock
    #: used to cover every request, which serialised readers: measured against the
    #: real ariane136 store, 8 concurrent clients got 1.12x the throughput of one
    #: and a 0.6 ms request waited 14.7 s behind a single net-context request.
    request_lock = threading.Lock()
    #: Per-thread read connections.  Set by ``serve``; absent in tests that bind a
    #: store directly, in which case reads fall back to that store.
    read_pool: "ReadPool | None" = None

    def do_OPTIONS(self) -> None:  # noqa: N802
        origin = self._allowed_origin()
        if origin is None:
            self.send_response(405)
            self.send_header("Allow", "GET, POST, OPTIONS")
            self.send_header("Content-Length", "0")
        else:
            self.send_response(204)
            self._send_cors_headers(origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        try:
            query = parse_parameters(parsed.path, parsed.query)
            if (self.read_pool is None or parsed.path == "/health"
                    or tool_name_for(parsed.path) in ("instance_power", "timing_gaps", "pin_engineering")
                    or parsed.path.startswith(('/native-queries/', '/timing-queries/'))):
                payload = self._get(parsed.path, query)
            else:
                with self._read_store() as store:
                    payload = self._get(parsed.path, query, store)
            if parsed.path == "/health":
                self._send(200, payload)
                return
            self._send(200, envelope(parsed.path, query, payload))
        except KeyError as exc:
            # CONTRACT 2: a missing target is a status, not an HTTP-shaped error
            # string.  str(exc) on a KeyError adds quotes, which is how the old
            # body ended up as {"error": "'... not found'"}.
            message = exc.args[0] if exc.args else "not found"
            self._send(404, error_envelope(parsed.path, "not_found", str(message)))
        except (ValueError, ContractError) as exc:
            self._send(400, error_envelope(parsed.path, "unavailable", str(exc)))
        except KernelUnavailable as exc:
            self._send(503, error_envelope(parsed.path, "unavailable", str(exc)))
        except KernelError as exc:
            self._send(exc.status or 502,
                       error_envelope(parsed.path, "unavailable", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self._send(500, error_envelope(parsed.path, "unavailable",
                                           f"{type(exc).__name__}: {exc}"))

    def do_POST(self) -> None:  # noqa: N802
        parsed_path = urllib.parse.urlparse(self.path).path
        try:
            if self.store.read_only and parsed_path != '/query':
                self._send(403, error_envelope(parsed_path, 'unavailable', 'database is explicitly read-only'))
                return
            parts = [urllib.parse.unquote(item) for item in parsed_path.split('/') if item]
            if len(parts) == 4 and parts[0] == 'snapshots' and parts[2] == 'analyses':
                body = self._read_body()
                if parts[3] == "instance-power" and tool_name_for(parsed_path) != "instance_power":
                    raise ValueError("use the canonical instance-power path")
                if parts[3] == "pin-engineering" and (
                        tool_name_for(parsed_path) != "pin_engineering" or parsed_path.count("/") != 4
                        or urllib.parse.urlparse(self.path).query):
                    raise ValueError("use the canonical pin-engineering path without query options")
                if parts[3] == "timing-gaps" and (tool_name_for(parsed_path) != "timing_gaps"
                        or urllib.parse.urlparse(self.path).query):
                    raise ValueError("use the canonical timing-gaps path without query options")
                if self.read_pool is not None and (parts[3] in ("instance-power", "timing-gaps")
                        or (parts[3] == "pin-engineering" and "request_id" in body)):
                    # These analyses only read DF. EF owns idempotency and all job writes.
                    with self._read_store() as reader:
                        payload = self._execute_analysis(parts[1], parts[3], body, reader)
                else:
                    with self.request_lock:
                        payload = self._execute_analysis(parts[1], parts[3], body)
                self._send(200, envelope(parsed_path, {}, payload))
                return
            if len(parts) == 3 and parts[0] == 'timing-queries' and parts[2] == 'import':
                if self.execution_client is None:
                    raise KernelUnavailable('execution service is not configured')
                body = self._read_body()
                if body:
                    payload = import_directed(self.store, self.execution_client, parts[1],
                                              body, self.request_lock)
                    if payload.get("import_status") == "waiting_for_writer":
                        self._send(202, payload)
                        return
                else:
                    with self.request_lock:
                        payload = timing_query_status(self.store, self.execution_client, parts[1])
                with self._read_store() as reader:
                    self._send(200, _timing_query_outcome(reader, payload))
                return
            if parsed_path == '/imports/ready':
                if self.execution_client is None:
                    raise KernelUnavailable('execution service is not configured')
                body = self._read_body()
                if body:
                    raise ValueError('ready imports accepts an empty JSON object')
                with self.request_lock:
                    payload = import_ready_bundles(self.store, self.execution_client)
                self._send(200, {'imports': payload})
                return
            if len(parts) == 3 and parts[0] == 'snapshots' and parts[2] == 'native-queries':
                if self.execution_client is None:
                    raise KernelUnavailable('execution service is not configured')
                query = self._read_body()
                detail = query.pop('detail', 'summary')
                payload = submit_native_query(self.store, self.execution_client, parts[1], query, self.native_root, detail=detail)
                self._send(200 if payload.get('status') in ('succeeded', 'failed', 'timed_out', 'cancelled', 'lost')
                           else 202, payload)
                return
            if len(parts) == 3 and parts[0] == 'snapshots' and parts[2] == 'timing-queries':
                if self.execution_client is None:
                    raise KernelUnavailable('execution service is not configured')
                query = self._read_body()
                # Only the execution service writes on submission. A bulk DF import
                # must not stall lookups of already committed snapshot inputs.
                with self._read_store() as reader:
                    payload = submit_timing_query(reader, self.execution_client, parts[1], query)
                    payload["name_check"] = _name_check(reader, parts[1], query)
                self._send(202, payload)
                return
            if parsed_path == "/query":
                body = self._read_body()
                with self._read_store() as store:
                    result = read_batch(body, lambda path, query: self._get(path, query, store))
                self._send(200, result)
                return
            if parsed_path == "/snapshots/from-run":
                payload = self._read_body()
                run_id = payload.get("run_id")
                artifact_id = payload.get("artifact_id")
                if not isinstance(run_id, str) or not run_id or not isinstance(artifact_id, str) or not artifact_id:
                    raise ValueError("run_id and artifact_id are required")
                if self.execution_client is None:
                    raise KernelUnavailable("execution service is not configured")
                with self.request_lock:
                    result = import_bundle(self.store, self.execution_client, run_id, artifact_id)
                self._send(201, result)
                return
            if parsed_path != "/snapshots":
                self._send(404, error_envelope(parsed_path, "not_found", "not found"))
                return
            body = self._read_body()
            with self.request_lock:
                result = self.store.register(body)
            self._send(201, result)
        except KeyError as exc:
            self._send(404, error_envelope(parsed_path, "not_found", str(exc)))
        except (ValueError, ContractError) as exc:
            self._send(400, {"error": str(exc)})
        except KernelUnavailable as exc:
            self._send(503, {"error": str(exc)})
        except KernelError as exc:
            self._send(exc.status or 502, {"error": str(exc)})
        except Exception as exc:                         # noqa: BLE001 - last resort
            # An unexpected bug used to close the socket with no response at all,
            # which a caller cannot distinguish from a dead service.  Answer with
            # the error instead, and let the log keep the traceback.
            self._send(500, error_envelope(parsed_path, "unavailable",
                                           f"{type(exc).__name__}: {exc}"))

    def _read_store(self):
        return self.read_pool.connection() if self.read_pool is not None else nullcontext(self.store)

    def _get(self, path: str, query: dict[str, str],
             store: "DataStore | None" = None) -> dict[str, Any]:
        if path == "/health":
            # The fingerprint says which build is running; it does not say which file
            # that build opened.  A service restarted against the wrong path answers
            # every request perfectly from the wrong store, so the identity travels
            # with the health answer and a caller can refuse to use it.
            database = self.store.identity()
            database["read_only"] = self.store.read_only
            return {"app": "data_foundation", "status": "ok",
                    "source_fingerprint": STARTUP_FINGERPRINT,
                    "database": database}
        if tool_name_for(path) == "pin_engineering" and path.count("/") != 4:
            raise ValueError("use the canonical pin-engineering path")
        if tool_name_for(path) in ("instance_power", "timing_gaps", "pin_engineering"):
            if store is not None:
                raise ValueError("poll analysis tickets individually, outside read batches")
            if self.execution_client is None:
                raise KernelUnavailable("execution service is not configured")
            sid = [urllib.parse.unquote(p) for p in path.split("/") if p][1]
            poll = {"instance_power": power_result, "timing_gaps": gap_result,
                    "pin_engineering": pin_result}[tool_name_for(path)]
            return poll(self._read_store(), self.execution_client, sid, query)
        store = store if store is not None else self.store
        if path.startswith('/native-queries/'):
            if self.execution_client is None:
                raise KernelUnavailable('execution service is not configured')
            return native_query_result(self.execution_client, path.split('/')[-1], query,
                                       detail=query.get('detail', 'summary'))
        if path.startswith('/timing-queries/'):
            if self.execution_client is None:
                raise KernelUnavailable('execution service is not configured')
            status, design_id, artifact_ids = timing_query_execution(
                self.execution_client, path.split('/')[-1], _int_param(query, 'wait_seconds', 0))
            if not artifact_ids:
                return _timing_query_outcome(store, status)
            with self._read_store() as reader:
                status['snapshot_ids'] = timing_query_snapshots(reader, design_id, artifact_ids)
                return _timing_query_outcome(reader, status)
        if path == "/designs":
            return design_catalog(store)
        if path.startswith('/imports/'):
            artifact_id = urllib.parse.unquote(path[len('/imports/'):])
            receipt = store.import_receipt(artifact_id)
            if receipt is None:
                raise KeyError('artifact import receipt not found: ' + artifact_id)
            return {'import_receipt': receipt}
        if path == "/scope":
            return resolve_scope(store, query)
        if path == "/snapshots":
            if query.get('detail', 'summary') not in ('summary', 'full'):
                raise ValueError('snapshot catalog detail must be summary|full')
            snapshots = store.snapshots(design_id=query.get("design_id"), run_id=query.get("run_id"))
            origin = query.get('origin', 'all')
            if origin not in ('all', 'flow', 'query'):
                raise ValueError('snapshot origin must be all|flow|query')
            if origin != 'all':
                snapshots = [s for s in snapshots if is_query_snapshot(s) == (origin == 'query')]
            if query.get("fields"):
                fields = query["fields"].split(",")
                allowed = {"snapshot_id", "design_id", "revision_id", "run_id", "stage", "created_at"}
                if not set(fields) <= allowed:
                    raise ValueError("unknown snapshot projection field")
                snapshots = [{key: row.get(key) for key in fields} for row in snapshots]
            elif query.get('detail', 'summary') == 'summary':
                snapshots = [{**snapshot_identity(row), 'created_at': row.get('created_at')} for row in snapshots]
            return {"snapshots": snapshots, 'delivery': {'detail': query.get('detail', 'summary'),
                    'full_details': recovery_path(path, query),
                    'snapshot_details': '/snapshots/<snapshot_id>?detail=full'}}
        if path.startswith("/runs/") and path.endswith("/summary"):
            run_id = urllib.parse.unquote(path[len("/runs/"):-len("/summary")]).strip("/")
            if not run_id:
                raise ValueError("run_id is required")
            return store.run_summary_for_run(run_id)
        if path.startswith("/runs/") and path.endswith("/metrics"):
            run_id = urllib.parse.unquote(path[len("/runs/"):-len("/metrics")]).strip("/")
            if not run_id:
                raise ValueError("run_id is required")
            return list_metrics_for_run(store, run_id, query)
        if path.startswith("/snapshots/"):
            parts = [urllib.parse.unquote(item) for item in path.split("/") if item]
            if parts[2:] == ["analyses", "timing-gaps"]:
                raise ValueError("use the canonical timing-gaps path")
            if parts[2:] == ["analyses", "pin-engineering"]:
                raise ValueError("use the canonical pin-engineering path")
            if parts[2:] == ["analyses", "instance-power"]:
                raise ValueError("use the canonical instance-power path")
            if len(parts) == 3 and parts[2] == "facts":
                return facts(store, parts[1], query, native_root=getattr(self, "native_root", None))
            client = self.execution_client
            if self.archive_client is not None and self.store.archives and not self.store.connection.execute(
                    'SELECT 1 FROM main.snapshots WHERE snapshot_id = ?', (parts[1],)).fetchone():
                client = self.archive_client
            if len(parts) == 6 and parts[2] == "compare" and parts[4] == "timing-paths":
                payload = compare_timing_path(
                    store, parts[1], parts[3], parts[5], query.get("to_path_id"),
                    mode=query.get("mode", "stage"))
                if query.get('mode') == 'experiment' and not query.get('fields') and query.get('detail', 'summary') == 'summary':
                    query = {**query, 'fields': 'timing,input_conditions,matching,analysis_context,interpretation'}
                    return metadata_view(payload, query, path, sparse_fields=True)
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 5 and parts[2] == "compare" and parts[4] == "metrics":
                name = query.get("name")
                if not name:
                    raise ValueError("name is required")
                return compare_metric(store, parts[1], parts[3], name,
                                      query.get("scene"), mode=query.get("mode", "stage"))
            if len(parts) == 5 and parts[2] == 'compare' and parts[4] == 'inventory':
                if query.get('include_native_area') == '1':
                    raise ValueError('native area analysis requires POST /snapshots/<id>/analyses/compare-inventory')
                return compare_inventory(store, parts[1], parts[3], query, self.native_root)
            if len(parts) == 5 and parts[2] == 'sources' and parts[4] == 'excerpt':
                snapshot = store.snapshot(parts[1])
                refs = [r for r in snapshot.get('source_artifacts', []) if r.get('artifact_id') == parts[3]]
                if len(refs) != 1:
                    raise KeyError('artifact is not attached to this snapshot')
                if client is None:
                    raise KernelUnavailable('execution service is not configured')
                ref = refs[0]
                result = client.artifact_excerpt(ref['run_id'], parts[3],
                    offset=_int_param(query, 'offset', 0), max_bytes=_int_param(query, 'max_bytes', 8192))
                if result.get('sha256') != ref.get('sha256') or result.get('size_bytes') != ref.get('size_bytes'):
                    raise ValueError('source excerpt identity differs from registered snapshot source')
                return {'snapshot_id': parts[1], 'source': ref, 'evidence': [ref],
                        'truncated': result.get('truncated', False),
                        'excerpt': excerpt_view(result, query)}
            if len(parts) == 3 and parts[2] == "resolve-object":
                return named_context(store, parts[1], query)
            if len(parts) == 3 and parts[2] == "metrics":
                return snapshot_metrics(store, parts[1], query)
            if len(parts) == 3 and parts[2] == "objects":
                return list_objects(store, parts[1], query)
            if len(parts) == 5 and parts[2] == 'objects' and parts[4] == 'relationships':
                return object_relationships(store, parts[1], parts[3], query)
            if len(parts) == 4 and parts[2:4] == ['objects', 'statistics']:
                return object_statistics(store, parts[1], query)
            if len(parts) == 3 and parts[2] in ('net-inventory', 'analysis-setup'):
                raise ValueError('EDA analysis requires POST /snapshots/' + parts[1] + '/analyses/' + parts[2])
            if len(parts) == 3 and parts[2] == 'timing-reports':
                payload = timing_report_paths(store, parts[1], query, self.native_root)
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 3 and parts[2] == 'timing-overview':
                if query.get('resolve', '0') not in ('0', '1'):
                    raise ValueError('resolve must be 0|1')
                if query.get('resolve') == '1':
                    raise ValueError('fresh STA requires POST /snapshots/' + parts[1] + '/analyses/timing-overview')
                payload = timing_overview(store, parts[1], query)
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 3 and parts[2] == 'routing-totals':
                return routing_totals(store, parts[1])
            if len(parts) == 3 and parts[2] == 'congestion':
                payload = congestion_grid(store, parts[1], query, self.native_root)
                return metadata_view(payload, query, path) if query.get('fields') or 'detail' in query else payload
            if len(parts) == 3 and parts[2] == 'run-inventory':
                payload = run_inventory(store, parts[1], self.native_root, stage=query.get('stage'),
                                        metric_names=tuple(query.get('metrics', '').split(',')) if query.get('metrics') else (),
                                        metric_contains=tuple(query.get('metric_name_contains', '').split(',')) if query.get('metric_name_contains') else ())
                if not query.get('fields') and query.get('detail') != 'full' and (query.get('metrics') or query.get('metric_name_contains')):
                    query = {**query, 'fields': 'run_id,stages.stage,stages.metric_reports'}
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 3 and parts[2] == 'help':
                return api_help(store, parts[1], query)
            if len(parts) == 3 and parts[2] == 'source-metadata':
                payload = source_metadata(store, parts[1], self.native_root)
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 5 and parts[2] == 'timing-paths' and parts[4] == 'engineering':
                payload = path_engineering(store, parts[1], parts[3], query)
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 5 and parts[2] == 'timing-paths' and parts[4] == 'clock-paths':
                payload = clock_paths(store, parts[1], parts[3])
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 5 and parts[2] == 'timing-paths' and parts[4] == 'endpoints':
                payload = path_endpoints(store, parts[1], parts[3])
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 5 and parts[2] == 'pins' and parts[4] == 'engineering':
                raise ValueError('native pin analysis requires POST /snapshots/' + parts[1] + '/analyses/pin-engineering')
            if len(parts) == 5 and parts[2] == 'instances' and parts[4] == 'engineering':
                payload = instance_engineering(store, parts[1], parts[3])
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 5 and parts[2] == 'instances' and parts[4] == 'power':
                raise ValueError('native power analysis requires POST /snapshots/' + parts[1] + '/analyses/instance-power')
            if len(parts) == 5 and parts[2] == 'instances' and parts[4] == 'pair':
                payload = instance_pair(store, parts[1], parts[3], query)
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 5 and parts[2] == 'instances' and parts[4] == 'pin-inventory':
                raise ValueError('native pin inventory requires POST /snapshots/' + parts[1] + '/analyses/pin-inventory')
            if len(parts) == 5 and parts[2] in ('instances', 'nets', 'pins') and parts[4] == 'provenance':
                if query:
                    raise ValueError('object provenance accepts no query filters')
                kind = {'instances': 'instance', 'nets': 'net', 'pins': 'pin'}[parts[2]]
                return object_provenance(store, parts[1], parts[3], kind)
            if len(parts) == 5 and parts[2] == 'nets' and parts[4] == 'engineering':
                payload = net_engineering(store, parts[1], parts[3], query)
                return metadata_view(payload, query, path) if query.get('fields') else payload
            if len(parts) == 3 and parts[2] == "timing-context":
                return metadata_view(timing_context(store, parts[1]), query, path)
            if len(parts) == 3 and parts[2] == 'constraints':
                if client is None:
                    raise KernelUnavailable('execution service is not configured')
                payload = constraint_context(store, client, parts[1], query)
                return metadata_view(payload, query, path)
            if len(parts) == 5 and parts[2] == "nets" and parts[4] == "routing-summary":
                if query.get('source', 'detailed') == 'global_route':
                    payload = global_route_summary(store, parts[1], parts[3], query, self.native_root)
                    return metadata_view(payload, query, path) if query.get('fields') else payload
                if query.get('source', 'detailed') != 'detailed':
                    raise ValueError('routing-summary source must be detailed|global_route')
                return routing_summary(store, parts[1], parts[3])
            # Facts no bundle carries, read from the flow's own tree: the SPEF
            # the run was timed with, the reports it wrote, and the producer
            # manifest naming artifacts the adapter never staged.
            if len(parts) == 5 and parts[2] == "nets" and parts[4] == "parasitics":
                return net_parasitics(store, client, parts[1],
                                      parts[3], query)
            if len(parts) == 3 and parts[2] == "artifacts":
                return artifact_manifest(store, client, parts[1], query)
            if len(parts) == 4 and parts[2] == "artifacts" and parts[3] == "files":
                return native_files(store, parts[1], query, self.native_root)
            if len(parts) == 5 and parts[2:5] == ['artifacts', 'files', 'excerpt']:
                return native_excerpt(store, parts[1], query, self.native_root)
            if len(parts) == 5 and parts[2:5] == ['artifacts', 'files', 'search']:
                return search_source(store, parts[1], query, self.native_root)
            if len(parts) == 5 and parts[2:5] == ['artifacts', 'files', 'json']:
                return source_json(store, parts[1], query, self.native_root)
            if len(parts) == 3 and parts[2] == "violations":
                return violations(store, parts[1], query, self.native_root)
            if len(parts) == 2:
                return metadata_view({"snapshot": store.snapshot(parts[1])}, query, path)
            if len(parts) == 3 and parts[2] == "summary":
                return metadata_view(store.run_summary(parts[1]), query, path)
            if len(parts) == 3 and parts[2] == "instances":
                name = query.get("name")
                if not name:
                    return list_objects(store, parts[1], {**query, "kind": "instance"})
                return {"snapshot_id": parts[1], "snapshot": snapshot_identity(store.snapshot(parts[1])),
                        "instances": store.find_instance(parts[1], name)}
            if len(parts) == 3 and parts[2] == "nets":
                name = query.get("name")
                if not name:
                    return list_objects(store, parts[1], {**query, "kind": "net"})
                return {"snapshot_id": parts[1], "snapshot": snapshot_identity(store.snapshot(parts[1])),
                        "nets": store.find_net(parts[1], name)}
            if len(parts) >= 4 and parts[2] == "timing-paths":
                snapshot_id, path_id = parts[1], parts[3]
                if len(parts) == 4:
                    payload = timing_path(store, snapshot_id, path_id)
                    return metadata_view(payload, query, path) if query.get('fields') else payload
                if len(parts) == 5 and parts[4] == "points":
                    return path_points(store, snapshot_id, path_id, query)
                if len(parts) == 5 and parts[4] == "nets":
                    return path_nets(store, snapshot_id, path_id, query)
                if len(parts) == 5 and parts[4] == "context":
                    return timing_path_context(
                        store, snapshot_id, path_id,
                        query.get("detail", "summary"),
                        _int_param(query, "relation_limit", 200))
                if len(parts) == 5 and parts[4] == "expand":
                    return timing_path_context(store, snapshot_id, path_id)
            if len(parts) == 3 and parts[2] == "timing-paths":
                return list_timing_paths(store, parts[1], query)
            if len(parts) == 3 and parts[2] == "timing-points":
                return list_timing_points(store, parts[1], query)
            if len(parts) == 3 and parts[2] == "observations":
                return list_observations(store, parts[1], query)
            if len(parts) == 3 and parts[2] == "evidence":
                return list_evidence(store, parts[1], query)
            if len(parts) == 6 and parts[2] == "records" and parts[5] == "fragments":
                if set(query) - {'fields', 'detail'}:
                    raise ValueError('fragment reads accept fields and detail only')
                payload = read_evidence(store, parts[1], parts[3], parts[4])
                if query.get('fields'):
                    result = metadata_view(payload, query, path)
                    for key in ('snapshot_id', 'record_type', 'record_id', 'available',
                                'returned', 'source_productions', 'production_basis'):
                        if key in payload:
                            result[key] = payload[key]
                    for original, projected in zip(payload['fragments'], result.get('fragments', [])):
                        projected.update({key: value for key, value in original.items() if key != 'fragment'})
                    return result
                return payload
            if len(parts) == 6 and parts[2] == "records" and parts[5] == "evidence":
                return {"evidence": store.record_evidence(
                    parts[1], parts[3], parts[4])}
            if len(parts) == 5 and parts[2] == "objects" and parts[4] == "context":
                return object_context(store, parts[1], parts[3],
                                      query.get("detail", "summary"),
                                      _int_param(query, "relation_limit", 200))
            if len(parts) == 4 and parts[2] == "objects":
                return store.object(parts[1], parts[3], expansion=query.get("expansion", "summary"))
            if len(parts) == 5 and parts[2] == "nets" and parts[4] == "context":
                return net_context(store, parts[1], parts[3],
                                   query.get("detail", "summary"),
                                   _int_param(query, "relation_limit", 200))
            if len(parts) == 4 and parts[2] == "nets":
                return store.net(parts[1], parts[3])
            if len(parts) == 5 and parts[2] == "nets" and parts[4] == "expand":
                return store.expand_net(parts[1], parts[3])
            if len(parts) == 4 and parts[2] == "physical":
                physical = store.physical(parts[1], parts[3],
                                          routing_limit=_routing_limit(query),
                                          routing_offset=_routing_offset(query))
                if 'x' in physical and 'y' in physical:
                    entity = store.entities_by_ids(parts[1], [parts[3]])[0]
                    scale = store.snapshot(parts[1])['run_summary']['dbu_per_micron']
                    physical.update(placement_geometry(physical, scale,
                        (entity.get('attributes') or {}).get('orientation')))
                payload = {"snapshot_id": parts[1],
                           "snapshot": snapshot_identity(store.snapshot(parts[1])),
                           "physical_context": physical}
                if physical.get("routing_truncated"):
                    # The page is a bounded view, so the envelope has to say so.
                    # Reporting `available` for a 100-of-1970 routing list is the
                    # silent truncation this project keeps having to remove.
                    payload["truncated"] = True
                    payload["limitations"] = [{
                        "field": "physical_context.routing",
                        "status": "truncated",
                        "returned": physical.get("routing_returned"),
                        "total": physical.get("routing_total"),
                        "next_offset": physical.get("next_offset"),
                        "reason": "routing list is paged; pass routing_limit=0 for "
                                  "every shape, or use routing-summary for totals",
                    }]
                return payload
        raise KeyError("not found")

    def _execute_analysis(self, snapshot_id: str, operation: str, query: dict, reader=None) -> dict:
        """Explicit write boundary. Tool-specific implementations are migrated to Toolkits next."""
        if self.store.read_only:
            raise ValueError('database is explicitly read-only')
        if self.execution_client is None:
            raise KernelUnavailable('execution service is not configured')
        client = self.execution_client
        store = self.store if reader is None else reader
        if operation == 'timing-gaps':
            return submit_gaps(store, client, snapshot_id, query)
        if operation == 'pin-engineering' and 'request_id' in query:
            return submit_pin(store, client, snapshot_id, query)
        if operation == 'instance-power' and 'request_id' in query:
            return submit_power(store, client, snapshot_id, query)
        if any(not isinstance(key, str) or not isinstance(value, (str, int, float, bool))
               for key, value in query.items()):
            raise ValueError('analysis query options must be scalar strings, numbers or booleans')
        query = {key: ('1' if value else '0') if isinstance(value, bool) else str(value)
                 for key, value in query.items()}
        if operation == 'net-inventory':
            if query:
                raise ValueError('net-inventory accepts no filters')
            return net_inventory(store, client, snapshot_id, self.native_root)
        if operation == 'analysis-setup':
            if set(query) - {'fields', 'detail'}:
                raise ValueError('analysis-setup accepts fields and detail')
            payload = analysis_setup(store, client, snapshot_id, self.native_root)
        elif operation == 'timing-overview':
            query['resolve'] = '1'
            payload = resolved_timing_overview(store, store, client, snapshot_id, query)
        elif operation == 'pin-engineering':
            name = query.pop('name', None)
            if not name or set(query) - {'fields', 'detail'}:
                raise ValueError('pin-engineering requires name and accepts fields and detail')
            return pin_engineering(store, client, snapshot_id, name, self.native_root, query=query)
        elif operation == 'pin-inventory':
            payload = pin_inventory(store, client, snapshot_id, query.pop('name'), query, self.native_root)
        elif operation == 'instance-power':
            payload = instance_power(store, client, snapshot_id, query.pop('name'), query, self.native_root)
            if payload['native_query']['status'] != 'succeeded':
                # Even a request for power_w alone must retain the recovery run.
                return dict(payload, resolution_status='partial', missing_fields=['power_w'])
        elif operation == 'compare-inventory':
            payload = compare_inventory(store, snapshot_id, query.pop('to_snapshot_id'), query, self.native_root, client)
        else:
            raise ValueError('unknown analysis operation')
        if operation == 'timing-overview':
            execution = payload['query_execution']
            if execution['status'] != 'succeeded' or not query.get('fields'):
                # Pending and failed runs carry a receipt, not engineering fields.
                return payload
            recovery_query = {key: value for key, value in query.items()
                              if key not in ('resolve', 'wait_seconds', 'endpoint_path_count')}
            recovery_query['check'] = query.get('check', 'setup')
            recovery = '/snapshots/' + payload['snapshot_id'] + '/timing-overview'
            try:
                return metadata_view(payload, recovery_query, recovery)
            except ValueError as exc:
                headers = 'checks.setup.paths,checks.hold.paths' if query.get('check') == 'both' else 'paths'
                route = recovery + '?' + urllib.parse.urlencode({
                    **{key: value for key, value in recovery_query.items() if key not in ('fields', 'detail')},
                    'fields': headers + ',object_facts_source,association_coverage'})
                raise ValueError(str(exc) + '; native query ' + execution['run_id']
                                 + ' already succeeded; correct the fields on ' + route
                                 + ' to reuse its complete result without another submission') from exc
        return metadata_view(payload, query, '/snapshots/' + snapshot_id + '/analyses/' + operation) if query.get('fields') else payload

    def _read_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 32 * 1024 * 1024:
            raise ValueError("request body must be a non-empty JSON object")
        payload = load_finite_json(self.rfile.read(length))
        if not isinstance(payload, dict):
            raise ValueError("request body must be a JSON object")
        return payload

    def _send(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(',', ':'),
                          allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        origin = self._allowed_origin()
        if origin is not None:
            self._send_cors_headers(origin)
        self.end_headers()
        self.wfile.write(body)

    def _allowed_origin(self) -> str | None:
        origin = self.headers.get("Origin")
        return origin if origin and origin != "*" and origin in self.cors_origins else None

    def _send_cors_headers(self, origin: str) -> None:
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")

    def log_message(self, format: str, *args: Any) -> None:
        pass


def serve(*, host: str, port: int, store: DataStore,
          kernel_url: str | None = None, kernel_token: str | None = None,
          archive_kernel_url: str | None = None,
          auto_import: bool = False,
          native_root: str | Path = DEFAULT_NATIVE_ROOT,
          cors_origins: tuple[str, ...] = ()) -> None:
    if auto_import:
        if store.read_only:
            raise ValueError('read-only serving cannot auto-import')
        if kernel_url:
            import_ready_bundles(store, LocalFirstKernelClient(kernel_url, token=kernel_token))
    handler = type("BoundHandler", (Handler,), {
        "store": store, "auto_import": auto_import,
        "native_root": Path(native_root),
        "cors_origins": cors_origins,
        # A reader per request thread; the writable store above stays for imports.
        "read_pool": ReadPool(store.path, archives=store.archives) if hasattr(store, "path") else None,
        "archive_client": (KernelClient(archive_kernel_url) if archive_kernel_url else None),
        "execution_client": (SnapshotExecutionClient(kernel_url, token=kernel_token,
                              source_client=KernelClient(archive_kernel_url) if archive_kernel_url else None)
                              if kernel_url else None),
    })
    ThreadingHTTPServer((host, port), handler).serve_forever()


def _name_check(store, snapshot_id: str, query: dict) -> dict:
    """Whether each requested timing name is an object of the snapshot it ran on."""
    facts_id = timing_fact_snapshot(store, store.snapshot(snapshot_id))['snapshot_id']
    checked = {}
    for key in ("from_pin", "to_pin"):
        name = query.get(key)
        if not name:
            continue
        found = {}
        for kind in ("pin", "instance", "net"):
            rows = store.entities_named(facts_id, kind, name)
            if rows:
                found[kind] = [row["object_id"] for row in rows[:5]]
        checked[key] = {"name": name, "exists": bool(found), "objects": found,
                        "object_facts_snapshot_id": facts_id}
    return checked


def _timing_query_outcome(store, status: dict) -> dict:
    """Say what the snapshot a query produced actually contains.

    A directed STA query answers with a report set, not a census, so an empty
    result has two causes that the report alone cannot separate: the requested
    name does not exist, or it exists outside the set this query asked for.
    ``name_check`` on submission rules out the first; these counts state the
    second, instead of leaving a caller to read zero paths as "not found".
    """
    if status.get("status") != "succeeded":
        return status
    results = []
    for snapshot_id in status.get("snapshot_ids", []):
        summary = store.run_summary(snapshot_id)
        counts = summary["record_counts"]
        context = summary["run_summary"].get("timing_context") or {}
        paths = counts.get("timing_paths", 0)
        results.append({
            "snapshot_id": snapshot_id, "timing_path_count": paths,
            "timing_point_count": counts.get("timing_points", 0),
            "coverage_scope": context.get("coverage_scope"),
            "reason": None if paths else "no_path_in_requested_set",
            "timing_paths": f"/snapshots/{snapshot_id}/timing-paths",
        })
    return {**status, "results": results}


def _int_param(query: dict[str, str], name: str, default: int) -> int:
    """Read a bounded integer query parameter, refusing anything unparseable."""
    raw = query.get(name)
    if raw is None or raw == "":
        return default
    if not raw.lstrip("-").isdigit():
        raise ValueError(f"{name} must be an integer")
    return int(raw)
