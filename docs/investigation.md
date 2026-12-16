# Durable timing investigation

The original `ask` command remains read-only. `investigate` is an explicit,
budgeted application that can submit supplementary STA through Toolkits and EF.
DF imports the result under a new identity; the investigation resumes on that
identity without changing the baseline. Four installed skills enter the runtime
input and their content hashes are retained in each checkpoint.

```bash
query-agent investigate 'Why did setup get worse?' \
  --snapshot BASELINE_SNAPSHOT --snapshot CANDIDATE_SNAPSHOT \
  --data-url http://127.0.0.1:18924 --kernel-url http://127.0.0.1:18700 \
  --state-root /absolute/path/to/my-investigation --model codex --codex-mode hosted
query-agent state INVESTIGATION_ID --state-root /absolute/path/to/my-investigation
query-agent resume INVESTIGATION_ID --state-root /absolute/path/to/my-investigation \
  --model codex --codex-mode hosted
```

Codex hosted mode uses one subscription session. A Codex agent that is already
the host uses `--model host` and the `act`, `poll`, and `evidence` commands on the
same application instead of launching another model. `--model flash` requires
`--flash-config` and a shared `--cost-ledger`; settings reference a user-only
credential file. Credentials never enter prompts or model traces.

`investigate --steps N` sets the persisted step budget in every model mode.
The default is 12 and the accepted range is 1–100. The tool call, analysis and
read byte budgets can also be set explicitly for larger investigations. Snapshots
of one run all have the `subject` role. For a comparison across runs of one design,
every snapshot of the first run is `baseline` and every other snapshot is `candidate`.
Regression checks cover multi-view scope assignment and hosted actions reaching
the persisted step limit. Observed or supported causal claims need evidence
from two distinct run IDs and at least one original source excerpt.

An existing host can retrieve the current `act --decision` format without an
investigation, service connection or model call:

```bash
query-agent decision-schema > decision-schema.json
```

This prints the same `InvestigationDecision` JSON Schema used by validation and
hosted mode, including answer/claim fields and their allowed values. It does not
change the action contract. Use `--output observation` after actions for new
evidence, and `evidence` pagination when a saved preview is truncated.

Each checkpoint contains fixed scopes, original skill versions, hypotheses,
counterevidence, saved wire responses, operation receipts, analysis identities,
budget usage and stop reason. Evidence pages retain a digest and continuation;
RFC6901 pointers select existing saved data. A limited preview is not missing
evidence. Partial delivery gets one review when useful budget remains; the agent
may still honestly stop when a required input or permission is unavailable.

Metric comparison uses stored observation names. For ORFS, use the `raw_key`
returned by `metrics`, such as `finish__timing__setup__ws`; its display alias `WS`
need not be a stored observation name. Verify units from the original source
when the comparison returns a null unit. For comparisons across runs or revisions,
select `mode=experiment` on `compare/{other_snapshot}/metrics`; the default
`stage` mode requires the same revision. Experiment mode preserves both identities
and returns observed deltas with input-condition evidence. Check those conditions
before interpreting a delta as physical improvement or causation.
Evidence pagination also updates the
investigation checkpoint, so retrieve pages for one investigation sequentially.

`--jev` opts into classification, evidence ranking and support advice. It requires
the configured launcher, price snapshot and shared cost ledger. It does not
authorize execution or prove causality. Low confidence/service failures return
to the main reasoner. Default adoption requires measured whole-task benefit;
classification accuracy alone is insufficient.

`export-professional-context` removes exact duplicate claims. Explicit hypotheses
and possible/unknown claims remain hypotheses. Limitation claims retain their
citations. Both exports read fixed inputs within the remaining time, tool-call
and byte budgets, including after an answer consumes the final model step.
Exported evidence pointers cover cited, scoped evidence with a source hash.
Uncited supplemental analysis failures stay in the investigation history.

`export-handoff` freezes input hashes, facts, unconfirmed hypotheses, evidence,
allowed actions and success criteria. ECO grants come from the operator and are
bound to a snapshot. `receive-handoff` accepts a package hash and permitted
proposal, submits one experiment, evaluates setup/hold in a fresh process, and
imports the result. A later investigation must review the result: execution
success does not mean timing closure. Flow and Code have contracts and rejection
checks; this iteration connects only one real Codex ECO receiver.

The investigation workflow and model adapters are implemented, but their
diagnosis accuracy and advantage over strong reusable scripts are experimental.
Consult the frozen comparison results before treating this build as validated.

## Stored connectivity

Version 0.3.0.dev9 uses the installed Data Interface 0.2.3.dev11 or later. A read such as `place -> global_route shared links "A" and "B"` or `全局布线 复核宏连接 "M"` needs physical facts for every named stage, including an intermediate one. The planner keeps the stated stage order, and the evidence reader verifies scope identity. Shared connections alone cannot establish a timing path. Additional actions or a request for causal explanation remain investigation work. The contract test covers timing-only scopes, extra clauses and three-stage ordering.

## Stage summaries and threshold checks

Version 0.3.0.dev10 requires Data Interface 0.2.3.dev12 or later within the 0.2 series. The planner can read a whole bound stage or only the sections specified by a short request. Inventory, core and region counts or macro names require physical facts. Clocks and worst stored max/min checks require timing facts. A mixed request requires both. Max/min select by path type and include asynchronous groups. They do not replace setup/hold signoff.

For comparisons such as `Is cts worst max slack no worse than at place?`, the receiver checks the required domains at both stages. A transition stays within one design, revision and run. Conditions are evaluated by the data service, preserving operands, comparison direction and evidence. A false condition is a valid observation. A missing observation, extra instruction or causal question still requires investigation. The contract tests cover reversed scope order, missing domains, differing runs and extra clauses.

### Start from one flow run

Version 0.3.0.dev11 uses the installed Data Interface 0.2.3.dev13 or later within the 0.2 series. For a complete stored question, the host can avoid discovering and passing individual snapshot IDs.

```bash
query-agent investigate '全局布线的时钟表和最差 max 路径' \
  --run "$RUN" --data-url "$DATA_URL" --state-root "$STATE" \
  --model host --output answer
```

Choose one of `--run`, explicit `--snapshot` IDs or `--scope-request`. Supply `--current place` to bind an unqualified question such as `时钟表`. A `--baseline` also requires a distinct `--current`. Data Interface resolves only unique original flow scopes. The application verifies snapshot, design, revision, run and stage again before creating a checkpoint. A disagreement stops creation. The normal domain, evidence and budget checks remain in force.

If the run or the complete request cannot be resolved, the CLI returns `needs_scope` with exit code 2 before opening an investigation. Clarify the question or start with explicit snapshot IDs. Once the scope is bound, inspect the status. Only `answered` is a completed answer. An `active` investigation still needs work. This host example makes no model call and submits no supplementary analysis. The new option does not enable automatic analysis or change other model modes.

## Bound caller background and single-process delivery

In 0.3.0.dev12 a platform caller can pass the complete user question verbatim
and provide `investigate --background PATH`. The JSON file holds `design_id`,
`text`, and an ordered `snapshots` array of `{snapshot_id, run_id}` objects.
The actual resolved identities and order must match before investigation
creation. The background is fixed on resume. The stored planner sees the
entire question alone. Requests that need a model retain `caller_background`
in the investigation context. Keep every user qualifier in the question.
Only caller-supplied context belongs in the file. It grants no permissions.

For explicit snapshots the platform can also pass `--output delivery`,
`--context-snapshot ID`, `--objective TEXT`, and `--package-output PATH`.
The context snapshot must be included in the request. The output file must
be new. A supported answer with evidence can export a professional context
in this same process. The export spends one more tool call to bind fixed
input identities. The answer view captures its citations before that step.
Only a reproduced stored answer includes `fact_packet`, `receipt`, and
`evidence_id`. Verify them against the exported context and bound results
before publishing. Keep this internal exchange out of the model prompt.
Use `--output answer` for ordinary interactive reads without a context export.

## Prepared result evidence

Since 0.3.0.dev13, a caller that already knows the exact result and permits
a stored read can request one initial review for an open professional question.

```bash
query-agent investigate "$QUESTION" --state-root "$ROOT" --model host \
  --data-url "$DATA_URL" --max-analyses 0 --prepare-review --background "$BG" \
  --snapshot "$DB" --snapshot "$METRICS" --snapshot "$STA" --output answer
query-agent context "$ID" --state-root "$ROOT" --opening
query-agent act "$ID" --state-root "$ROOT" --data-url "$DATA_URL" \
  --decision decision.json --output observation
```

Use the ordered background contract above. For a comparison, supply all
snapshots of the reference run first and the candidate second. The normal
whole-question planner has priority. On a miss, one unique physical, metrics
and timing binding per role permits a stored summary or review. The read
uses the ordinary step, tool, byte and time budgets. It needs at least two
steps and two tool calls available at creation. No automatic review runs
with semantic judgments enabled. Missing data, limited previews and extra
conditions still require attention. Omit the flag to avoid prefetching.

An active response has `answer: null`. With one complete measured result,
`evidence_only` contains the receipt, `measurements_from` evidence ID, cited
measurement text and an optional display for a host to pass to a limited
decision worker (`readings`). This display gives direction and scales watts
to mW and power changes to µW. It omits snapshot IDs. The host must retain the
original question, constraints, bindings and receipt. A worker's judgment is
unverified. The reading alone cannot establish a cause or authorize adoption.

The hosted opening keeps the caller's background, question, enabled skills
and evidence. Request `context` without `--opening` for the full tool catalog.
For sufficient evidence only, the following shape works with `act`.

```json
{"action":"answer","reasoning_summary":"Only the reported corner is covered.","measurements_from":"REPLACE_WITH_EVIDENCE_ID","answer":{"outcome":"answered","summary":"REPLACE_WITH_THE_SUPPORTED_ANSWER"}}
```

The application inserts one observed claim with the original values, units
and snapshot IDs after checking provenance, content hash, fixed identities,
metric proof and comparison direction. Displayed deltas use ten significant
digits. Full evidence stays in the checkpoint. Reserve one of eight claim
slots and cite other conclusions separately. If incomplete, investigate or
use `outcome: partial` with `missing_evidence`. The existing pre-delivery
review still applies. A measurement reference never verifies free text.

## Final PPA conditions

With Query Agent 0.3.0.dev14 and Data Interface 0.2.3.dev28, pass a complete
condition directly to the standard planner. For a comparison, bind the
reference run first. One unique final metrics snapshot per role is enough.

```bash
query-agent investigate '功耗至少降了 5 微瓦且建立裕量损失不超过 2 皮秒吗？' \
  --snapshot "$REFERENCE_ORFS" --snapshot "$CANDIDATE_ORFS" \
  --data-url "$DATA_URL" --state-root "$ROOT" --model host --output answer
```

An exact match uses one budgeted metrics read and two steps. Query verifies
the saved packet and runs the SDK condition against the ordered scopes
before answering. Full delivery adds the ordinary input inventory read.
An answered condition has `derivation: ppa_check`, the raw measurement
receipt and a cited evidence ID. Read `answer.matched` for the decision,
including false, and `answer.checks` for each operand, operator, unit and
outcome. Changes are candidate minus baseline. `answer.measurements` retains
the measured values at their recorded corner. Comparison uses the original
decimal readings. The display can use ps, mW and µW.

The receipt covers the raw packet. Save the question and ordered identities
with it to recompute a verdict. A changed proof or incorrect unit fails
verification. Incomplete readings, ambiguous scopes, unseen corners,
causal explanations and instructions to adopt still need investigation.
A positive result does not grant validation or adoption. Manual, context
and judgment modes keep their existing policy.
