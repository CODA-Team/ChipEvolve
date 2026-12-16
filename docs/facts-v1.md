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

## Evidence

The receipt is SHA-256 of the UTF-8 JSON object containing exactly `version`, `scope`, `snapshot_id`, `selectors` (excluding detail), `answer`, `missing_fields` and `proof`. Use Python JSON with sorted keys, compact separators, ensure_ascii=False and allow_nan=False. The full and compact variants share this receipt. The full proof maps labels to snapshot identities, registered artifact digests and available source locators and derivation details. Repeated evaluation conditions reference a full label through `same_conditions_as` within the packet. Path sequence hashes cover the available point ID, ordinal, pin, instance name and SI arrival in report order. Summary also carries the database SHA-256.

The receipt secures a replay against an independently retained digest. It cannot authenticate an untrusted producer. Source checks on reads resolve registered identities. Check file bytes separately when independent verification is needed. Review proof content and access controls before sharing proprietary data. No server-side cache or retention is needed. Keep the full packet for offline use.
