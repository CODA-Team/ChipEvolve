# Engineering facts v1

This read interface answers bounded engineering questions from explicitly named snapshots. It does not submit STA, choose a latest run, read arbitrary files or modify a snapshot. The existing record, fragment and analysis APIs remain available.

## Run the synthetic example

With the installed wheel, pick a new output directory outside the checkout.

```bash
python examples/mini_facts.py /tmp/ce-facts-demo
python -m openroad_app_data_foundation --read-only --no-auto-import \
  --host 127.0.0.1 --port 18924 --db /tmp/ce-facts-demo/snapshots.sqlite
```

In another terminal use the following read. A signed slack of +0.042 ns has WNS 0 ns. The example is synthetic. The input, a full proof and a database are generated together.

```bash
curl -fsS 'http://127.0.0.1:18924/snapshots/tutorial-finish/facts?task=metrics&names=WS,WNS,TNS,AREA&detail=full'
```

## Read contract

Use `GET /snapshots/{id}/facts?task=…` or the same local path in a read batch. Encode individual segments and query values. The host binds the snapshot IDs. A uniquely resolved scope advertises likely data domains in `fact_domains` based on stored record counts. This hint never guarantees metric, coverage or source availability.

| Task | Selectors and answer |
| --- | --- |
| metrics | Required comma-separated canonical `names`. Optional `corner`, `scene`. Returns value, unit and declared context per unique metric. No implicit sibling unit declarations. |
| critical | Optional `check=setup\|hold\|both` (setup), `limit=1..10` (1 per check), exact startpoint, endpoint, group and corner. Minimum normalized slack in the matching stored sample, report order for ties. Includes path-local ID, endpoints, timing, source-path point count, cell and wire increments and largest adjacent step. |
| profile | Accepts the critical selectors and adds the maximum reported source-path slew in ns and load in fF. Includes the number of reported values and breaks ties in source order. An unresolved unit or no reported values produces a gap. |
| pair | Required distinct instance identifiers `name` and `with_instance`, optional example `limit`. Placed bbox-center Manhattan distance in µm, count of distinct indexed shared SIGNAL nets and bounded names. Direct connectivity cannot establish a timed path. |
| review | Baseline metric snapshot plus `timing` and `physical`, candidate metric `to` plus `to_timing` and `to_physical`. Optional `names` and `check`, same defaults as summary. Each side requires the same design, revision, run and database digest internally. Across runs, the usual metric comparability checks still apply. Also reports changes by instance name and compares the names at the ends of independently selected minima. No matching of path IDs, causal inference or adoption decision. |
| inventory | Indexed instance, net and macro counts. Native declared counts are checked independently. |
| instance | Required exact `name` or object ID. Master, bounding box, placement in µm and indexed pin and net counts. |
| net | Required `name` or object ID. Directional pin counts, fanout and a bounded preview, optional `limit=1..10` (3 per role). |
| changes | Required candidate `to`. Inventory change counts by unique exact name, optional `limit=1..10` (3 examples). Incomplete inventories cannot establish removal. |
| compare | Required candidate `to` and metric `names`, optional `corner` and `scene`. Returns both sides. Deltas require matching stage, source authority, units, context and nonempty equal recorded evaluation conditions. No causal attribution. |
| summary | Start on metrics. Required `timing` and `physical` IDs. Optional `corner`, `check` and `names` (WS,WNS,TNS,HOLD_WS,AREA,POWER_TOTAL). Requires matching design, revision, run and a single matching original database digest. |

All tasks support `detail=compact` (default) or `full`. The 0.2 envelope tool is `engineering_facts`. Missing or ambiguous rows, unverifiable references and uncertain coverage surface as `partial` and explicit missing keys. Unknown selectors or incompatible scopes fail with HTTP 400. A missing target returns 404. No match in a sample is a gap. Requested top K and bounded examples do not imply exhaustive coverage. Read `matching` and `examples_truncated`.

The source path excludes clock sections and time before the first data point. Adjacent points on the same nonempty original instance contribute to the cell sum. Other adjacent steps contribute to the wire sum. These are report differences, not independently measured device or RC effects. Native unlabelled points follow OpenSTA SI. Explicit units are converted before selection and aggregation. A missing path slack unit blocks a ranked fact.

## Paired timing regressions

In 0.2.2.dev14 use `task=timing_regressions&to=ROUTE_ID&detail=full` on a placement snapshot. Require distinct original unfiltered stages of a single run, design and revision. Optional `check=setup|hold|both` defaults to both. Optional `limit=1..10` defaults to one largest decline **per check**. The response presents the most negative newly failing pair separately when present. No path name or supplemental analysis is required.

Each check includes both sample sizes, independent minima, ties, negative and unmatched negative counts, paired counts by direction and new negative crossings. Pair only keys unique on both sides. The ordered key includes native startpoint, endpoint, check, group, corner, analysis, path type, both clocks and both clock edges. Ties use this key and then local path ID for individual minima. Unpaired rows have an absent endpoint pair, a different context for those endpoints, or an ambiguous shared key. `before.sample` and `after.sample` in the proof include a hash over all ranked rows, sampling limits and `negative_gaps` by check with reasons, native key, slack and local path ID. These rows describe sample coverage. A missing sample cannot establish that a path disappeared. Missing coverage or evidence, an invalid key or slack unit, no unique pair for a requested check or an incomplete selected sequence returns partial with no aggregate answer.

All changes use signed after minus before in ps. Compare exact decimal values of the reported numbers. Do not apply a noise threshold. Arrival change is first data point change plus same-instance and other adjacent increments plus the difference of path arrival less final data-point arrival. Slack change is required change less arrival change for setup, the reverse for hold, plus a reported residual. Keep both residuals even when they are zero. No rounding or adjustment is inferred. Common segments match a unique ordered pin pair and classification on both sides. Rising increments are adverse for setup, falling for hold. The largest adverse change uses lexical segment order for ties. Pin sequences may change even on a paired key. Full proofs include timing inputs, selected path references and digests of each ordered source sequence. Differences in recorded clock conditions, constraints, libraries, sampling and parasitic inputs limit interpretation. No causal attribution, sign-off, job submission or automatic design change follows.

## Evidence

The receipt is SHA-256 of the UTF-8 JSON object containing exactly `version`, `scope`, `snapshot_id`, `selectors` (excluding detail), `answer`, `missing_fields` and `proof`. Use Python JSON with sorted keys, compact separators, ensure_ascii=False and allow_nan=False. The full and compact variants share this receipt. The full proof maps labels to snapshot identities, registered artifact digests and available source locators and derivation details. Repeated evaluation conditions reference a full label through `same_conditions_as` within the packet. Path sequence hashes cover the available point ID, ordinal, pin, instance name and SI arrival in report order. Summary also carries the database SHA-256.

The receipt secures a replay against an independently retained digest. It cannot authenticate an untrusted producer. Source checks on reads resolve registered identities. Check file bytes separately when independent verification is needed. Review proof content and access controls before sharing proprietary data. No server-side cache or retention is needed. Keep the full packet for offline use.

## Whole-population and stage reports

`pin_counts` uses native pin SigType and counts unconnected SIGNAL pins. `receivers` aggregates every receiving instance and the native driver and load relations. First and last examples are ordered by native name. A truncated driver list or incomplete geometry produces partial coverage.

`fanout` ranks SIGNAL nets by native load count. `largest` ranks placed bbox areas, breaking ties by descending native name. `nearest` excludes the reference instance and compares Manhattan distances between box centers. Other name ties use ascending order. Rank comparisons retain integer DBUs, including twice the coordinate for centers. Invalid rows sort first so even a limit of one exposes a broken population. Verify the indexed and declared counts in the proof. Limits of 1 to 10 control only the answer size.

`turnover` compares exact instance names. `movement` uses the lower-left placement location. `net_history` follows an exact native name. `path_history` matches a unique path with the same endpoints, check, group and corner at each stage. Supply `to` and optionally `via` for histories. Stages must be distinct within one design, revision and run. Movement accepts the uniquely resolved native spelling or its equivalent escaped bus indices and dollar signs. Both raw names and IDs remain in the proof. Ambiguous names and duplicate members that resolve to one object are rejected. Differences are final minus first. Changes of constraints, parasitic estimates or clocks between stages prevent causal conclusions.

`path_map`, `peak_load` and `path_review` resolve registered timing and physical sources, optionally using a named physical snapshot with the same database digest. The review joins native objects and connectivity to each ordered source_path occurrence. Clock sections are excluded. Reported maxima and adjacent increments use first occurrence for exact ties. Path slack ties use native startpoint then endpoint. Missing placement, incomplete mappings or ambiguous matches prevent a complete review.

`directed` requires the parent snapshot, explicit check and endpoint, and a named timing supplement. The supplement must target that endpoint alone and match the original context and input artifact digests. A read never submits STA. A sample with the requested name is insufficient. The result is bounded by native report_checks selection and its per-endpoint limit.

## Offline archive preparation

When random writes to a shared disk dominate first import, build a separate archive on a fast local scratch volume. Reserve space for the database and WAL there, and a full new file on the destination volume. Prefer local SSD scratch. Use memory-backed space only after checking the user cgroup memory limit, current consumption and concurrent jobs. The command uses the same DataStore registration and normal checkpoint. It runs SQLite quick_check and checks registered counts on scratch. It then writes a private copy next to the destination, flushes it and compares its full SHA-256 with the source in a sequential read before exclusive publication. Keep active databases and live writers on separate paths. The destination must support hard links.

```bash
python -m openroad_app_data_foundation.build_archive --scratch "$FAST_VOLUME" \
  --output "$ARCHIVES/new.sqlite" "$PLACE_EXPORT/query-data" "$ROUTE_EXPORT/query-data"
```

Save the printed SHA-256 with the input identities. The digest covers the entire archive file. A query receipt covers an individual request and its sources. Serve the archive with the usual read-only flags. This procedure leaves existing files and the normal online importer unchanged.

## Connectivity reports

In 0.2.2.dev11, request `instance_links`, `macro_links`, `net_links` or `shared_links` with `name`, optional `to` and intermediate `via`. For the shared report also give `with_instance`. The read validates one raw database reference and seven coverage labels at every stage. Only distinct stages of a single design, revision and run are comparable. Exact object IDs are local to each stage. The resolved native names must agree.

The service reads records through the snapshot connection. Pin inventories cross-check parent and ownership edges. Network totals cross-check forward and reverse connections, native fanout, declared driver IDs and driver roles. Internal outputs and input ports drive. INOUT is counted as a load following the extractor. Receiving instances exclude ports and count each owner once. Large populations can reuse the immutable placement projection. Sparse or older snapshots use bounded record batches. No read builds an index or submits a tool.

- For an instance, use the native SIGNAL pin type even when a pin is disconnected. A missing connection is null. Return the first local inputs and highest-load distinct output nets, sorting ties by native name. The macro variant also requires macro classification.
- For a network, return sorted drivers (at most ten, otherwise partial), load and receiving instance counts, owner bbox union in micrometres, macro and standard-cell counts, and first and last macro names. The empty union is null.
- For two different instances, compute bbox-center Manhattan distance and the intersection of directly connected SIGNAL nets. This establishes no timing path.
- Example lists default to three and allow 1–10. Totals precede slicing. One stage returns a flat record. Ordered comparisons return stages, plus last minus first load_change for nets or unchanged over bbox, orientation, SIGNAL pin and distinct connected net counts for cells. Missing coverage or inconsistent evidence yields a partial report with no answer.

The proof uses `links.<stage>` for ordered scope verification. Check `tests/test_connectivity.py` for ports, disconnections, multi-driver networks, corrupt relationships, owner deduplication, empty unions and comparison boundaries.

## Stage reports and limits

In 0.2.2.dev12, a single snapshot can supply `task=stage_facts&sections=inventory,core,clocks,max,min`. Select any nonempty subset without duplicates. The receipt covers the selected sections and source bindings. Request `detail=full` to retain the proof. A missing required section gives `partial` with no answer. Omitted sections do not require evidence.

| Section | Returned fields and scope |
| --- | --- |
| inventory | Declared and indexed instance and net counts, native macro classification and standard cells counted as non-macros |
| core | `core_bbox_um`, `macro_area_um2`, `macro_area_percent`. Add full macro bbox areas in integer DBU². Each macro contributes once, even across overlaps. Divide by core rectangle area for the percentage. This says nothing about occupied union area or standard-cell utilization. |
| clocks | At most 256 distinct named clocks, sorted by name, with period converted to ns using the source unit and a boolean virtual flag. The loaded constraints must resolve to one source. An empty table is insufficient evidence. |
| max, min | Minimum slack across all stored checks of each requested path_type, including asynchronous groups. Ties use native startpoint then endpoint. Count and report references must agree. Directed or filtered samples are ineligible. The result describes recorded checks and cannot establish exhaustive signoff. |

Use `task=region_macros&bbox_um=[0,0,10,10]` for positive-area instance counts and the sorted complete macro names. Coordinates accept up to 18 decimal places, with exact conversion at DBU edges. Above 256 matching macros or when names are ambiguous, the whole list is unavailable. Use `region_counts` for counts alone. Encode query parameters with an HTTP client.

The existing `measure` selector accepts `macro_area_percent`, `max_period_ns`, `min_period_ns`, `virtual_clock_count`, `physical_clock_count` (non-virtual), `max_slack_ns` and `min_slack_ns` with the definitions above. Prefix these or the four inventory fields with `delta_` for destination minus origin. Supply `to` exactly when requesting transitions. Distinct stages must share a design, revision and run. Other fields read the destination when present. A delta includes both operands and separate proofs. Count deltas may be signed. A request comprises 1–8 distinct names or 1–8 comparisons, all combined by AND. Equality and strict inequality differ. A false `all_match` is a measured outcome. Missing evidence gives no verdict.

Tests in `tests/test_stage_facts.py` cover units, ties, evidence damage, transitions, filtered paths, incomplete geometry, microscopic overlap and the macro list bound.

## Routing grid ranking

With a registered native stage and its flow tree configured by `--native-root`, a single read can join ranking to placement.

```bash
curl -fsS "$URL/snapshots/$SID/facts?task=hotspots&layers=M2,M4&limit=3&detail=full"
```

- `grid_rank` takes exact, comma-separated layer names and an optional limit from 1 through 10 (default 1). The first three cells here are drawn from M2 and M4 combined. A missing layer blocks the entire ranking. The result includes cell count, positive overflow count, total overflow and ranked cells, even when every overflow is zero.
- `hotspots` adds standard cell counts, macro counts and sorted macro names. The same snapshot must supply complete location and classification coverage and a unique original database source. Edge contact has zero area. Any missing region evidence or more than 256 matching macros in one region blocks the combined answer. A geometric intersection cannot establish a cause.
- The only admissible source is a unique producer-declared `reports/<technology>/<design>/<revision>/<stage>.congestion.tsv` under the configured root. Require the native run, design, stage, a registered `inputs/native_manifest.json` source, size and SHA-256. Query supplements and file arguments cannot supply a grid. The service trusts the producer metadata in the registered snapshot.
- The eight columns are layer, x/y indices, lower x/y edges in DBU, capacity, usage and overflow. Validate unique indices, complete shared rectangular axes from zero, increasing coordinates and finite nonnegative quantities. Overflow is max(usage minus capacity, 0). Sort by decreasing overflow and usage/capacity (zero for zero capacity), then natural layer order and increasing x and y indices. Use the next grid edge or final die boundary for the upper edges. The proof records the selected line numbers, per-layer counts, source digest, DBU scale and per-region evidence.
- The first scan validates the entire declared file. Reuse the ten highest cells per layer only while file identity, size, nanosecond modification/change times and declared digest match. No persistent index is required. As with other native reads, use a trusted, stable flow tree. Complete coverage refers to the declared grid. An absent or undeclared report cannot be reconstructed from placement.

[grid_fixture.py](../examples/grid_fixture.py) projects a trusted archived OpenDB inventory into a separate physical test fixture. It verifies the collector receipt and output digests and assigns a distinct snapshot ID. Never publish that database as the source snapshot.

### Negative sample worksheet and explicit completion

With 0.2.2.dev15, add `coverage=negative` to `timing_regressions` to retain
all paired negative target rows in `after.sample.negative_pairs` and raw
report locators in each gap. Duplicate target keys stay ambiguous even
if absent in the baseline. With this selector a valid sample may have zero
shared keys and an empty ranking. Missing checks still fail closed.

`POST /snapshots/{baseline}/analyses/timing-gaps` accepts only `to`, explicit
`check` (setup, hold or both), the receipt for this exact covered request
without a limit and a stable 32-character lowercase hexadecimal `request_id`.
The service reconstructs the worksheet, accepts 1 to 256 absent endpoint
pairs matching the original analysis and corner, and submits one fixed
Toolkits task to EF. Reads and batch reads never schedule it. Only the
explicit POST may create a job. A read-only service rejects that POST.

GET the same route with the returned ticket fields except `snapshot_id`
and optional `wait_seconds` from 0 to 120. The service checks the request
binding, EF run, staged input digests and downloaded report size and digest.
Only completed runs return `baselines` ordered by check (setup first)
and worksheet gap order. Each reading identifies the target path and a
JSON pointer in the EF report. A missing directed reading has a reason
and a corresponding entry in `missing`. While pending or failed, no
baselines are returned. Poll outside batches. All source snapshots remain
unchanged. The worker requires eda-toolkits 0.1.1.dev4.
