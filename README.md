# EDA Toolkits

OpenROAD/ORFS tool commands and native result normalization live here. Execution
Foundation manages their lifecycle through its existing plugin contract.
Data Foundation stores and relates the exported facts and source identities.

Install a wheel into a dedicated environment, then materialize plugin manifests
in a runtime directory using `eda-toolkit configure --output DIR`. The manifest
uses that environment's Python and the installed module. It contains no copied
adapter code or dependency on a sibling checkout. Point Execution Foundation's
`--plugins-root` at that directory; admission remains an EF-owned decision.

`eda-toolkit doctor --config CONFIG` checks explicit tool configuration. Running
an analysis requires an explicit submission; reading data never runs a tool.
Tool binaries, ORFS checkout and licensed technology libraries are deployment
inputs, and are not bundled in the wheel.

OpenSTA timing evidence uses the original report array index. SPEF readers resolve
the declared name-map IDs and pin delimiter while preserving byte offsets for
source evidence. Lightweight buffer ECO candidates carry `routing_verified: false`,
`parasitics_verified: false`, and `exploratory_only: true` on candidate artifacts
and in the exported timing context.

## Frozen shared objectives

`eda_toolkits.objectives` is a small public helper for platform consumers.
`load_objective(path)` checks the frozen JSON identity; `verify_conditions(goal,
sdc=...)` checks the actual Liberty and SDC contents. `append_objective(prompt)`
and `objective_messages(payload)` expose `EDA_PLATFORM_OBJECTIVE` to the actual
professional model request. `bind_task_objective(spec, path=None)` stages the
same goal through existing TaskSpec fields, without a new service or API.
`condition_id(goal)` identifies comparison conditions by contents rather than
machine paths; `require_same_conditions(left, right)` rejects mixed-condition
measurement comparisons. None of these functions score or promote candidates.

The `chip-evolve.objective.v1` document contains `design_id`, `reference_run_id`,
`conditions` (toolchain, actual libraries and SDC with SHA-256, corner, clock,
propagation, parasitics and units), `constraints` (timing, legality, power and
separate cell/core/die area limits), and a canonical `objective_id`. Goals are
explicit opt-ins; professional native evaluation and final measurement are
labelled separately. Runtime goal files belong outside source repositories.

## Combined snapshot coverage

Since 0.1.1.dev3 an `openroad` extraction retains the physical declarations from
its own successful OpenDB step before normalizing timing. It writes one
`coverage.json` with source `openroad`, preserving partial geometry, empty
reports and unsupported timing as declared. Stale, malformed or missing
OpenDB coverage fails the combined extraction. Standalone `opensta` reports
carry no inferred physical coverage. Re-export old combined snapshots to
obtain the missing evidence. Archive tests exercise actual normalization for
populated, empty and unsupported reports and reject stale and invalid inputs.

## Directed timing batches

Version 0.1.1.dev4 adds `timing_pairs_task(snapshot, targets, request_id)`
in `eda_toolkits.jobs`. The named `timing_pairs` report loads the original
database and analysis inputs in recorded library order. Each of up to 256
pairs gets its own max or min check with exact start and end filters,
20 paths per group and one per endpoint. Names are data. No caller Tcl
is needed. Use the installed adapter on the worker as well as the client.

The raw report is a JSON array of [index, native JSON] entries. Null means
a lookup failed. The extractor log and generated script are separate
artifacts. The public `eda_toolkits.openroad.timing_batch.parse_batch`
checks order, group, path type, endpoints, clocks, edges and source path.
It accepts constrained checks and output delays. It returns ps readings
or a reason for each unresolved pair. A malformed report fails validation.
The caller must independently bind the original corner and analysis.
