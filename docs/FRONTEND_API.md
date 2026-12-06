# ChipEvolve frontend API

The Web client calls `admin/release/frontend_api.py`. The BFF reads experiment receipts from the deployment's `state_root` and calls Execution Foundation (EF) and Data Foundation (DF) over HTTP. A TUI can use the same BFF or use `chip-evolve.py status` and `watch` alongside the EF and DF read APIs.

```bash
python3 admin/release/frontend_api.py --config /path/to/local.json \
  --host 127.0.0.1 --port 18930 --cors-origin http://localhost:5173
```

The server reads the `chip-evolve.local.v1` deployment's `kernel_url`, `data_url`, `state_root`, and `designs`. It binds only to `127.0.0.1` (default), `::1`, or `localhost`, which resolves to the IPv4 loopback for this server. The default port is `18930`.

## HTTP endpoints

| GET route | Query parameters | Response |
| --- | --- | --- |
| `/api/health` | | `{service, status, kernel, data, designs}`. `service` is `chipevolve-frontend-bff`. `status` is `ok` when EF `/kernel/health` and DF `/health` report `ok`, otherwise `degraded`. An unavailable service has `{status: "unavailable", http_status}`. |
| `/api/designs` | | `{designs, catalog}`. `catalog` is the DF `/designs` envelope or `null` if unavailable. Both routes return configured design entries with `design_id` and available `nickname`, `top`, `platform`, `corner`, and `clock_period_ns`. |
| `/api/experiments` | `design` (optional), `include_summary` (`1`/`true`/`yes`, optional) | `{experiments: [...]}`. Lists directories with `request.json` or `validation-request.json`. Rows contain `design_id`, `key`, `capability`, `status`, `has_result`, `updated_at` (UTC ISO 8601), and `lifecycle`, plus `result` summary when `include_summary=1`. |
| `/api/experiments/{design}/{key}` | | The experiment row plus `request`, `result`, and `branch_outcomes` when a branch outcomes receipt exists. `result` is `null` until `result.json` exists. The summary includes available identity, `metrics`, `route_drc`, delivery and feasibility fields, and `candidate_count` for collections. |
| `/api/runs` | `design_id`, `status`, `project_id`, `plugin_id`, `limit`, `offset` | EF `{runs: [...]}`. |
| `/api/runs/{run_id}` | | EF `{run: {...}}`, including stage and attempt IDs. |
| `/api/runs/{run_id}/logs` | `attempt_id`, `offset`, `max_bytes` | EF `{logs: {...}}`. |
| `/api/runs/{run_id}/timeline` | `after_event_id`, `limit` | EF `{timeline: [...]}`. |
| `/api/runs/{run_id}/events` | `poll_ms`, `max_seconds` | Bounded SSE stream. |
| `/api/snapshots` and `/api/snapshots/{tail...}` | DF selector parameters | DF `/snapshots` or nested snapshot endpoint with the original query string and DF response envelope. |

Experiment `status` is the current status receipt or `{ "status": "in_progress" }` before the first receipt. A matching successful recovery adds `delivery_recovered: true`. Each lifecycle entry contains a path relative to the experiment and available `phase`, `status`, `state`, `run_id`, `reason`, `waiting_for`, and `identity` fields. Completed lifecycle receipts are omitted.

Unknown routes and missing experiments return `404` with `{ "error": "not_found" }`. Invalid path components, including traversal, return `400`. The EF and DF proxies preserve upstream JSON error status codes and envelopes. An unavailable upstream returns `502` with `{ "error": "upstream_unavailable" }` on proxy routes.

## CORS and authentication

Repeat `--cors-origin` for each exact browser origin. An allowed `Origin` receives `Access-Control-Allow-Origin` with its value, `Access-Control-Allow-Methods: GET, OPTIONS`, `Access-Control-Allow-Headers: Content-Type, Authorization`, and `Vary: Origin`. CORS headers are omitted on requests without an allowed origin. `OPTIONS` always returns `204` with an empty body and needs no token.

With `--token SECRET`, requests other than `OPTIONS` require `Authorization: Bearer SECRET`. Missing or invalid credentials return `401` with `{ "error": "unauthorized" }`. Without `--token`, GET requests need no credentials. Browser clients using a token can include the header with streaming `fetch`. The API accepts `GET` and `OPTIONS`, and returns `405` for other methods after authentication.

## Run cursors and SSE

- EF `/logs` uses byte offsets. Select an `attempt_id` from run detail, start with `offset=0`, and pass the returned `next_offset` to the next request for that attempt. Track a separate offset for each attempt. `truncated: true` means more bytes are available. EF decodes each page as UTF-8 with replacement for incomplete or invalid sequences. Advance using `next_offset` independently of the decoded text length. EF's aggregate view without an `attempt_id` has no `next_offset`.
- EF `/timeline` returns events in order. Omit `after_event_id` on the first request, then use the last returned `event_id` as the exclusive cursor. An empty page leaves the cursor unchanged. `limit` accepts 1 through 1,000. An unknown cursor returns `400`.
- SSE sends `Content-Type: text/event-stream` and `Cache-Control: no-cache`. Events use an `event: <name>` line, one `data: <JSON>` line, and a blank line. `status` carries `{run}` on the initial observation and when run detail changes. `timeline` and `log` carry the nonempty EF `{timeline}` and `{logs}` pages. Each stream starts with fresh cursors.
- `poll_ms` defaults to `500` and is clamped to `100..5000`. `max_seconds` defaults to `30` and is clamped to `1..300`. Both accept integers. `done` carries `{reason, status}` and closes the stream. `reason` is `terminal` when the run reaches `succeeded`, `failed`, `cancelled`, `timed_out`, or `lost` and the available pages have been read, or `timeout` when the stream reaches its deadline. A failure after streaming begins sends `reason: "upstream_error"` with an additional `http_status` field.

## CLI exit codes

| Code | Meaning |
| --- | --- |
| `0` | Command succeeded. |
| `2` | CLI usage or input error. `validate` also uses `2` for a completed proof that did not pass and returns its receipt on stdout. |
| `3` | `WorkPending`. Stdout contains a JSON receipt identifying the pending work. Use the receipt to reconnect to that work. |
| `1` or other nonzero | Command failed. |

`status --design` lists queued and running EF jobs for the selected design. `watch --design ... --run-id ...` also accepts legacy `a2-flow` runs under the design's ORFS nickname when their EF `experiment_id` names a local experiment directory for that design. This ownership rule also applies to legacy jobs in `status`.
