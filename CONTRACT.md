# Data Interface contract 0.2

## Timing completion

SDK 0.2.3.dev26 uses Data Foundation 0.2.2.dev15. For a worksheet,
`timing_regressions` accepts the additional selector `coverage=negative`.
The service retains paired target negatives and both report locators
in `after.sample.negative_pairs`. Gaps carry report locators. A complete
worksheet can have zero shared pairs. The usual ranking without this
selector still requires at least one unique pair per requested check.

`review_timing(client, run, before, after, save, *, check="both", complete_missing=False, resume=False, wait_seconds=120)`
pins two original scopes and stores a verified worksheet. Explicit completion
can POST to `/snapshots/{before_id}/analyses/timing-gaps` with exactly
`to`, `check`, the covered fact `receipt` (no limit) and a stable 32-digit
lowercase hexadecimal `request_id`. Only 1 to 256 missing endpoint pairs
with matching corner and analysis qualify. Reuse the exact intent and
service after a lost response. GET the same path with ticket fields except
`snapshot_id` plus `wait_seconds` in 0..120. A pending or failed job is
partial with missing baselines. A successful execution may still lack
individual paths. No polling or replay submits a job. Explicit completion
may recover an intent without a ticket via the original idempotency key.

Rows retain local target IDs, target `slack_ps`, report locators and source
(stored, directed or missing). Only available baselines have `before_ps`,
`delta_ps` and `newly_negative`. Nonnegative to negative counts as new.
An EF report pointer refers to the individual native JSON in the batch.
The worksheet never revises the original fact packet or its ranking.
Use one writer per trusted file. The saved SHA-256 changes at checkpoints.
`replay_timing(raw, receipt)` checks the file against an independently
trusted digest and recomputes the worksheet. This does not authenticate
the service or redownload EF bytes. The optional CLI output views
`--brief`, `--rows` and `--columns` are mutually exclusive.

## Negative slack breakdown

SDK 0.2.3.dev31 adds `compile_timing(question)` for a two-stage numerical
review. The short form is `BASE TARGET setup|hold|both` using distinct
canonical stages. A scoped negative slack breakdown can omit the check
to review both. A separately named negative sample stage must agree
with the destination. The parser supports a bounded set of complete
requests and returns a plan or `None`. It supplies no execution permissions.

`explain_timing(raw, receipt, *, reports, client=None)` verifies the saved
worksheet before examining any reports. It uses the original sample
references or a directed batch pointer and retains report bytes as
`<sha256>.json` in a private directory. The caller owns this directory.
Only an explicit client may fetch missing bytes. Offline mode needs the
original record, a separately trusted SHA-256 and all referenced files.
Missing or inconsistent evidence for a claimed pair fails the operation.
The CLI uses `--explain DIR` and requires `--kernel URL` for online use.
It cannot combine the breakdown with `--columns`.

The receipt covers the unchanged review. The SDK recomputes the derived
fields on every read. `summary.report_sha256` lists the reports read.
For each check, `summary.breakdown` maps `worst_new` and `largest_loss`
to local path IDs or null. One ranks newly negative samples by target
slack, the other ranks all declines among negative targets by signed
change. Ties use ascending local ID. `paths` retains each leader once.
Unresolved rows have no breakdown and do not enter the rankings.

Each known pair has a `breakdown`. Native second values are converted
to ps. All `delta_ps` entries are target minus baseline. Positive entries
in `slack_contributions_ps` improve slack. Setup uses the change in required
time minus the change in arrival. Hold reverses both signs. The first
data point, cell increments, wire increments and arrival residual account
for arrival. Adjacent pins on the same nonempty instance form a cell
segment. Other adjacent pairs form wires. A separate slack residual
retains the discrepancy between reported slack and the timing equation.
Only matching directed pin pairs with the same class that occur once on
each side can be the most adverse shared segment. Its `increment_change_ps`
is the raw signed change. Internal pin sequences may differ. This is
an accounting of reported samples and does not establish physical causes
or full-design closure.

## Paired timing regressions

SDK 0.2.3.dev25 with Data Foundation 0.2.2.dev14 supports the read-only task `timing_regressions` with required `to`, optional `check` (setup, hold or both, default both) and `limit` (1 to 10 per check, default 1). Use distinct original stages of the same design, revision and run. The stage question `place to global_route timing regressions` takes no endpoint names. A ranked request such as `place to global_route hold timing regressions top 3` must specify one check. Ambiguous scope, an extra condition, an execution request or a request for causal attribution remains unresolved.

The answer includes independent sample minima, unique pair counts, ambiguous and missing rows, negative slack crossings and the largest signed declines in ps. Only exact native endpoints, group, analysis, corner, check, path type, clocks and clock edges can match. Changes are target minus source. Setup uses required minus arrival and hold the reverse. Arrival changes include the first source point, cell and wire increments over the original data sequence and a residual. Slack also retains a residual. Only unique shared adjacent segments with the same classification are compared. Stage timing inputs may differ. Never infer sign-off or physical causes from this comparison.

Full packets retain both timing input sets and unmatched negative samples. SDK checks include stage roles, counts, selected sequence proof presence and numerical balances. Use `StageSession.select_timing_gaps(receipt, check="setup", side="after")` to project a retained verified packet. Use `before` for the first stage. Each item gives the full key, local path ID, slack in ps and reason (`absent_endpoints`, `different_context` or `ambiguous`). Empty lists are valid for a covered check. Partial comparisons, missing checks and missing receipts are errors for this projection. Retrieve a saved packet through `session.replay` with an independently retained receipt first. No field implies permission to run additional analyses.

## Measured conditions

In 0.2.3.dev20 `FactSession.ask` and `ask_many` can evaluate complete
final PPA conditions on the caller's pinned measurements. Bind one result
or pass baseline first, candidate second. The ordinary lookup language takes
precedence. This client operation adds no HTTP task, tool action, model call
or analysis. `compile_question` keeps its original read-only grammar.

- Supported quantities are signed setup and hold slack (`WS`, `HOLD_WS`),
  `TNS`, `HOLD_TNS`, instance `AREA` and `POWER_TOTAL`. A nonzero constant
  needs a matching unit. Examples include `WS >= 40 ps`, `功耗<2.3mW` and
  `面积≤700 µm²`. SI symbols are case-sensitive. A bare zero is allowed.
  Conditions can also compare two measures of the same dimension.
- For a pair, specify the candidate for absolute bounds. A leading
  candidate subject can govern coordinated conditions. Relative comparisons
  use candidate minus baseline. Examples include `功耗下降至少5微瓦`,
  `delta_WS>=-2 ps and delta_POWER_TOTAL<-5 uW` and `候选功耗<2.3mW且WS>0`.
  Up to eight distinct terms can use a single conjunction or disjunction
  in a printable question of at most 512 characters. Mixed connectives,
  unrecognized qualifiers and causal questions stay unresolved.
- An available `ppa_check` contains `answer.matched` (a boolean),
  `mode` (`all` or `any`), ordered `snapshot_ids`, `measurements` and
  `checks`. Each check reports `field`, `change` (true for a difference),
  `unit`, `actual`, `op`, `limit`, optional `limit_field` and `matched`.
  Decimal strings express both operands in native units (ns, W, um^2).
  A false predicate is a complete answer. Partial results carry no verdict.
  These checks convey no signoff, causal attribution or adoption decision.
- The SDK checks the original fields, finite values, units, source references,
  snapshots, measurement context and reported differences. Where supplied
  in the result it also checks objective, conditions and measured values.
  Integrity failures raise an error. The derived answer cites `source_receipt`
  and `projection` of a verified read. Save trusted source proofs separately.
  `replay` alone returns the underlying read. To recompute the judgment
  use `ask_many([question], saved=proofs)` with the same bindings.
  Missing coverage stays unresolved offline.

Since 0.2.3.dev21, a repeated baseline measure must name the same
quantity as the candidate measure. Possessives, run labels and shared
comparisons such as `Is area or power lower than the baseline run?`
resolve against the existing bindings. The parser does not select a run.
A candidate-minus-baseline expression cannot assign the candidate role
to an unqualified absolute bound later in the question. An explicit
savings threshold applies only to power or instance area.

In 0.2.3.dev23 explicit paired comparisons accept directional amounts,
loss bounds relative to baseline and joint checks with a common subject.
For example, `降功耗至少 5 微瓦了吗？` is `delta_POWER_TOTAL<=-5uW`,
and `Is setup and hold slack each no worse than baseline?` requires both
`delta_WS>=0` and `delta_HOLD_WS>=0`. Here `两项时序裕量` means the two
signed worst slacks. A shared numerical bound requires the same dimension
and a candidate subject. A reference to the same operating conditions and
measurement scope requires the usual verified paired measurements. A
different corner, comparison with another run or additional decision
remains unresolved. The SDK never executes a model rephrasing.

Since 0.2.3.dev23 an available `ppa_check` includes `answer.expression`.
Each available cohort condition also includes `expression`. The SDK builds
it from the actual parsed terms, without substituting a candidate value
for a field comparison. It must round-trip with the same role binding,
terms, units after conversion, strictness and logical operator. If it does
not fit the input grammar it is null. Keep the original question. Check the
interpretation before reusing the expression in a new scope. It does not
certify the user's intent, snapshot identity, eligibility or analysis scope.

### Cohort conditions

In 0.2.3.dev22 pass `checks` as a list or tuple of separate nonempty
questions to `screen_results(..., tradeoffs=True)`. Each is an independent
test on all eligible candidates remaining after any explicit `where`
filter. Neither Pareto dominance nor the power step policy filters the
answers. All candidates, including exclusions, still require evidence.
Missing evidence keeps the entire answer null.

For a complete screen, `answer.checks` follows input order and preserves
duplicates. Inspect each item's status separately from the measurement
status. An available item lists matching run IDs in cohort order and
`evaluations` with the per-run comparison operands and verdicts. Read
the source receipt from the corresponding row by run ID. An empty match
list is conclusive only for the evaluated scope. An unsupported item has
status `needs_investigation` with its original question and no verdict.
No extra read occurs. Replaying the full comparison proofs with a different
list of checks recomputes all verdicts from the original measurements.

## Stage work lists

Version 0.2.3.dev24 adds `read_sheet(client, run_id, questions=None, *,
certified=None, saved=None, receipt=None, offline=False)` and `chip-sheet`.
These use stored reads only. The host controls the service and the approved
contracts. Never expose `certified` to an untrusted question planner.

- With just a nonempty list of complete question strings, use ordinary stage
  parsing with the standard flow labels. No default stage is inferred.
  Items get decimal string IDs starting at 1, including repeated messages.
- With just a certified nonempty array, read the canonical reports in order.
  Each record has exactly a unique nonblank string `id`, `question` and
  inner `answer_schema`. The normal canonical report limitations apply.
  The host must certify field meanings, order, units, scope, filters and
  agreement with the entire text. A schema cannot validate arbitrary prose.
- With both, treat the certified list solely as templates. A new question
  must match exactly one. Keep the literal prose, stages, units, checks and
  limits. Only role-bound native names may vary for pin counts (a JSON
  array of the same length), receivers, shared nets, nearest instances,
  movement, peak load and directed timing. Reparse all selectors from the
  new text using the approved schema. Other supported stored reports require
  identical text. No approximate matches or unapproved fallback.
- Resolve each needed stage once through `from_run`. Unavailable stages
  block dependent rows. Conflicting scope identities invalidate the batch.
  For a directed path only, look up the original run's indexed snapshots
  with that exact parent and only the specified `to_pin`. Reject ambiguity.
  The service must independently verify the original timing inputs.
  Missing supplemental results can require analysis. No job is started.
- The `eda.stage-sheet.v1` record contains `run_id`, `scopes`, `supplements`,
  ordered `items`, `results` by ID, `proofs` by fact receipt and `summary`.
  Only `available` rows have answers. The summary includes `completed`,
  `total`, `fact_reads` (fact request attempts, excluding scope and catalog
  reads) and `pending`. Follow up using the original prompt and full row.
  Clipped shared-net lists and failed output contracts remain unresolved.
- Pass the saved file as bytes with a separately trusted SHA-256 hex digest.
  A digest provides integrity only. The caller must know the original source
  is trusted. For online recovery, pin the same run again and recheck the
  endpoint catalog. Reuse complete evidence by snapshot and exact selectors,
  including any supplemental snapshot ID. Recompute the requested projection
  and retry missing or partial reads. Each new record holds only the evidence
  used for this request. Offline mode performs no service calls and uses the
  original scope and supplement bindings. Missing packets stay unresolved.
  Never carry these packets into a different run. Only templates transfer.

### Timing selection

SDK 0.2.3.dev33 adds `compile_timing_focus(question)` and
`focus_timing(evidence, question)`. The latter requires the unmodified
output of `explain_timing` from a verified worksheet. It makes no calls
and does not authenticate a caller's in-memory object. The compiler accepts
a short form and a limited set of equivalent Chinese and English phrases.
Unrecognized requests compile to `None` and cannot be ranked.

```text
setup|hold all|new|old slack|loss|cell|wire|required TOP_N [MIN_PS]
```

* Use negative target samples only. Choose a positive integer (one to
  nine digits). The optional minimum is a nonnegative decimal magnitude
  in ps. Match the minimum inclusively without rounding.
* `new` requires nonnegative baseline slack, `old` requires negative
  baseline slack. With `all slack`, a baseline is unnecessary. All other
  queries return `needs_baseline` without matches or paths if any sample
  in the selected check lacks a baseline.
* `slack` selects target slack. `loss` selects target minus baseline slack.
  The other metrics select their signed slack contributions, including
  the opposite signs of setup and hold. Only strictly negative values
  qualify. A component can be adverse even when total slack improved.
  These terms measure changes and cannot establish physical causes.
* An available result includes the full qualifying count in `matches`
  and up to TOP_N `paths` with `path_id` and `signed_ps`, sorted by signed
  value ascending and then path ID lexicographically. Both statuses
  include `query`, `negative` and `unresolved`. Preserve the parent review
  identity with these local path IDs. No conclusion extends beyond the sample.

#### Repeated adverse segments

From SDK 0.2.3.dev35, use `explain_timing(..., segments=True)` to
retain an additional `adverse_segments` index. Each paired path ID maps to
a list of directed pin pairs, kinds and signed slack effects as decimal
strings in ps. The default output and existing receipts stay unchanged.
The same selection syntax accepts `shared`, `shared-cell` or `shared-wire`
in the metric position, e.g. `setup new shared 3 0.5`.

* Only target violations with strictly worse total slack qualify. Apply
  MIN_PS to each path's adverse effect before aggregation. This effect
  equals minus the change in the arrival increment for setup and the
  change itself for hold. Only segments occurring once in each stage
  qualify. Missing baselines still produce `needs_baseline`.
* Require at least two distinct paths per ordered pair of pins and
  kind in the same check, path group, corner, analysis, launch and
  capture clocks and edges. Never merge across these conditions.
* An available result includes `regressions` for the chosen cohort before
  the segment filter, `matches` before truncation, and up to TOP_N
  `segments`. Rank by descending `path_count`, ascending `sum_signed_ps`,
  then lexicographically by from pin, to pin, kind and the conditions
  (group, corner, analysis, source clock, target clock and respective edges).
  Each entry includes its identity and `paths` with `path_id` and
  `signed_ps` ordered by ID. Aggregation counts a common effect once per
  matching path. The sum cannot be interpreted as TNS, a causal estimate,
  or a predicted improvement.

#### Timing request lists

Since 0.2.3.dev41, `compile_timing_requests(questions, check=check,
templates=templates)` compiles a nonempty list of nonblank printable strings
without I/O. Use the check from the bound review (`setup`, `hold` or
`both`). The compiler returns an ordered `items` list, a list of distinct
canonical `selections` in first-use order and a Boolean `segments`.
Pass the latter to `explain_timing` when verifying the original review.
Run `focus_timing` once per selection on that evidence.

* Items preserve `question` and one-based `selections` indices. A question
  that cannot be handled in full has a `reason` of `unrecognized`,
  `outside_review` or `ambiguous` and no indices. Requests longer than
  512 characters remain unrecognized. Keep these questions open.
  All referenced results must be available before a question is complete.
  A plan alone cannot authorize any analysis.
* All single focus requests are supported, plus
  `both all|new|old cover[-cell|-wire] N[/M] [MIN_PS]`. N applies to
  setup and M to hold. Omit M for equal independent budgets. Each
  segment minimum is inclusive per path. Limited whole Chinese and
  English equivalents must identify both checks and separate budgets.
  A combined budget cannot be expressed by the dual form.
* Optional host-approved `templates` map literal question strings to
  nonempty lists of single-check short forms. Each of `{n}` and `{ps}`
  may occur once in the source. Every selection must bind all supplied
  slots in the corresponding count or minimum position. For an inclusive
  path count use `>={n}` and the required per-path minimum. Recheck all
  bounds after substitution. Other characters, including whitespace,
  case, punctuation and units, match literally. Do not use task input as
  the source of approved templates. Their engineering meaning is the
  responsibility of the host. Overlapping matches or a conflict with
  built-in parsing leave the question open. Accepted template items have
  `source=template`.
* Plans refer only to selections on a single verified review. Reuse
  questions and templates across designs, never results or evidence.
  Preserve the original plan and compare it before resuming work.
* Since 0.2.3.dev42 the built-in coverage parser also recognizes
  independently ordered English and Chinese clauses. It requires a
  worsening violation population, check scope, recurring adverse segments,
  a bound segment budget and a distinct-path coverage goal. Additional
  filters and loss limits must match in full. Unknown qualifiers and
  repeated fields leave the message unresolved.
* One message may combine independent built-in requests. Separate them
  with `;` or `；`, or use an explicit additional request such as
  `. Also list ...` or `。另外列出...`. Every part needs its own
  complete scope. The original message remains one item with all
  selection indices in order, including repeated indices. No part
  inherits filters or approval from another. A missing or unrecognized
  part blocks the whole item. Template approval still requires a match
  on the entire original text.

#### Distinct path coverage

Since 0.2.3.dev40, `cover`, `cover-cell` and `cover-wire` apply the
same eligibility rules as the corresponding shared rankings. For example
`setup all cover-wire 3 0.9` allows at most three wires. It seeks to
cover as many distinct worsening paths as possible. This accepts a
positive segment budget, never a path count inequality. Missing baselines
produce `needs_baseline` without a selection or bounds.

* For each eligible segment consider its set of qualifying paths.
  Drop sets contained in an earlier set in the shared ranking. Select
  by most additional paths, breaking ties by earlier rank, until out
  of budget or paths (`method=marginal`). If the original first N cover
  more distinct paths, use those instead, omitting redundant entries
  (`method=frequency`).
* Each selected segment retains its one-based original `rank`, all
  its qualifying `paths` and sorted `additional_paths` IDs first
  covered here. `matches` includes redundant eligible segments.
  `covered`, `top_covered` and `coverable` count distinct paths in
  this selection, the original first N and all eligible segments.
* `upper_bound` is the lesser of `coverable` and the sum of the N
  largest remaining set sizes after containment elimination. A discarded
  set can always be replaced with its superset at no extra cost.
  `proven_optimal` means the selection attained this bound for path
  count. Otherwise optimality is unknown. No severity or repair effect
  is optimized.
* `uncovered` lists every other regression by ascending `delta_ps` then
  `path_id`. The reason is `budget` if a qualifying segment could cover
  it or `no_repeated_segment` if none could at these filters.

#### Coverage decisions

SDK 0.2.3.dev36 accepts `setup all shared-wire >=16 0.9` and a limited
set of fully specified Chinese and English equivalents. Use the same
check, population and shared metric as above. Explicitly indicate an
inclusive minimum of 2 to 999999999 paths with `>=` or `≥`. The per-path
minimum in ps is mandatory. A bare positive integer in the fourth
position continues to request a ranking.

The verified selection has `query.min_paths` and `query.limit=1`.
An available result retains the leading segment if any, even when it
falls short. `matches` still counts all repeated segments after applying
the per-path minimum. `meets` is true exactly when one or more reach the
requested coverage. A result with `needs_baseline` omits `meets` and
the leading segment. Do not interpret missing values as false.

### Stored measurement checklists

In SDK 0.2.3.dev39 a host may authorize stored measurements with
`text_design`, `stages` and `stage_measures`. The last is a nonempty list
of distinct field names from [scoped measurements](#scoped-measurements)
including the stage scalars and their supported `delta_` variants.
Optional `current` and `baseline` identify host-bound stages. A baseline
requires a distinct current stage. Without those bindings, name the stage
or the directed pair explicitly. An explicit pair fixes the direction.
Non-change terms in that question apply to the destination. The host may
also allow `stage_sections` in the same checklist. Section questions still
require an explicit stage. No additional keys or mixed task objects are
accepted. Existing checklists grant no additional access.

Pass a nonempty array of single-line questions. A complete supported Chinese
or English question or a canonical field expression such as
`place -> global_route delta_net_count<=0` must bind to 1–8 distinct
terms. Compare all terms or request all values. Numeric timing thresholds
in prose must specify units. The checklist also accepts explicit decimal
ps thresholds exactly representable at the ns selector precision. This
does not change output units or authorize a request for ps output.
An unsupported qualifier, unit, disjunction or unapproved measurement
leaves the whole question pending.

Matched items use `template="measure"`, canonical `measures` and a fixed
`answer_schema`. Each answer follows the measurement service shape with
the stage, relevant domains and operands, and either `values` or ordered
`checks` with `all_match`. A false result is complete. The proof covers
the stored values. The SDK evaluates the canonical predicates in decimal
arithmetic. It packs whole questions by directed stage identity into
reads of at most eight distinct fields. A partial proof permits narrower
reads of complete questions. Failed verification stops the group.

For offline follow-ups supply saved bytes and a separately trusted digest.
A verified observation may support changed thresholds or a subset of
its fields only under the same directed snapshots. The complete source
field set must still be authorized. Previously computed verdicts are never
inputs. Missing evidence leaves the question pending. Keep the original
archive for future follow-ups.

### Stored section checklists

SDK 0.2.3.dev38 adds a read-only form of `certified`. For section-only
access the host supplies exactly three keys. `text_design` is a nonblank registered design ID.
`stages` is a nonempty list of distinct stage identifiers.
`stage_sections` is a nonempty list of distinct strings from the first
column below. Each section has a fixed output shape.

| Section | Fields |
| --- | --- |
| `inventory` | `instance_count`, `standard_cell_count`, `macro_count`, `net_count` as integers |
| `core` | `core_bbox_um`, `macro_area_um2`, `macro_area_percent` |
| `clocks` | `clocks` array containing `name`, `period_ns` and boolean `virtual` |
| `max`, `min` | Respective object with `startpoint`, `endpoint` and `slack_ns` from the lowest-slack stored sample of that check type |

Use a nonempty question string array. Every question must name a single
bound stage. Supported Chinese and English phrases can request several
complete sections at once. No implicit current stage, custom schema, unit
conversion, new computation or interpretation of other conditions is
provided. Each question must match in full. Unsupported wording or any
unapproved section leaves that entire question pending. Malformed inputs
and design mismatches are errors. The caller must select a trusted run
and validate that the stored report definitions fit the task.

The resulting batch uses `task_outputs` and retains item order. Each item
records the original design-bound question in `request`. Matched items
have `template="stage_facts"`, `stage`, `sections` and `answer_schema`.
Within one stage, distinct requests can share a verified union of their
sections. Each item cites that receipt and projects only its own fields.
A partial union allows narrower reads to recover available parts.
Verification failures on the joint request stop that group. Offline
replay needs saved evidence and a trusted digest as usual. This mode
does not broaden the wordings authorized by existing typed checklists.

### Typed tasks

SDK 0.2.3.dev32 accepts an ordered checklist with `tasks` in place of
`reports`. This nonempty array contains **host-reviewed** examples, including
all output rules. Supply a separate request object or a nonempty array of
objects for one design as `questions` to `read_sheet` or via the JSON file
for `chip-sheet --questions`. Use the same format for each example and request.

Hosts may call `compile_checklist(reviewed, stages=..., current=None,
path_check=None, exact_paths="stored", vary_regions=False, text_design=None)` offline.
This packages a nonempty list of already reviewed examples as an ordered
checklist. Each example must yield the same unique plan and projection
alone and against the final list. Redundant examples may be dropped.
Unsupported examples or conflicts fail with a one-based index. This checks
binding only. The host still owns review of the supported question wording,
flow, physical meaning and delivery rules.

* Each has exactly seven keys. `design`, `question` and `tie_rule` are nonempty
  strings. `units`, `tolerance` and `match_rules` are objects. `answer_schema`
  is exactly `{"type":"object","properties":{"answer":SCHEMA},"required":["answer"]}`.
  SCHEMA is a supported report projection. All resolved scopes must agree
  with the requested design ID. Examples from another design may be used.
* Require a unique question match before comparing the four delivery rules
  and projection. Compare their JSON contents exactly, ignoring object key
  order. If the request allows arbitrary array elements via `"items":{}`,
  the certified projection may require a specific type. This also preserves
  the string type from the native link layout for name lists. The item records
  `typed_array=true`. The host certifies that each template implements its
  stated rules. The SDK neither converts units nor interprets new tie rules.
* The sheet records `task_input` as `single` or `batch`, and each item's
  original `request` and one-based `template` string, or `unmatched` fields.
  Malformed inputs fail. Unmatched rows remain pending without a facts read.
  All normal freshness, evidence and explicit analysis requirements apply.
* `task_outputs(sheet, answers_by_id)` needs exactly one answer per item,
  including duplicates, with no missing or extra projected fields.
  It returns `{"answer":value}` for a single object or an ordered array of
  these objects for an input array. This is a formatting check only.
  The caller must verify all source packets and calculation results first.

#### Host-bound question text

From 0.2.3.dev37, setting `text_design` on a typed checklist to a nonblank
registered design ID enables a second input form. Supply a nonempty array
of nonblank question strings. A unique match inherits the approved schema,
units, tolerance, tie rule and match rules. The item records
`inherited_rules=true` and a derived `request` using the actual question
and bound design. Unmatched items retain only the question and design in
`request` and stay pending. Output order and duplicate handling follow the
batch contract. The host must ensure that the reviewed rules apply when
the caller supplies text alone.

Omit the key to require full tasks. Even when enabled, a typed request
must contain all seven fields and meet the normal rule checks. Its design
must match the bound ID. Never mix objects and strings. Resolved scopes
must belong to that design. Text matching gives no authority to start a
calculation.

### Ordered reports and path questions

SDK 0.2.3.dev27 also accepts an approved object in `certified`. Use an
ordered, nonempty array of distinct stage labels in `stages` and an array
of certified reports in `reports`. Optional keys include `current`
(one of these stages) and `path_check` (`setup` or `hold`). The latter is
required for canonical exact path reports. The host certifies max/setup
and min/hold equivalence for its exporter. All-stage path and cell
comparisons use two or three stages and end at `current` if supplied.
For cells, unchanged compares bbox, orientation, SIGNAL pin count and
distinct SIGNAL net count across all named stages.

From SDK 0.2.3.dev30 the ordered form accepts two more optional keys.
`exact_paths="fresh"` requires `path_check` and withholds all exact endpoint
trace answers until a new analysis is verified. It leaves worst-report
reads unchanged. The default `"stored"` still honors explicit fresh wording.
`vary_regions=true` permits different valid positive-area rectangles in
microns and the accompanying `around` name on certified intersection
questions. The supplied rectangle alone defines the region. The name is
descriptive and does not establish its location. This option defaults to false.

Only the object form expands substitution to checked path endpoints and
connectivity names. Preserve quote boundaries and all text outside the
parsed slots. Quoted identifiers allow native escapes before square
brackets and dollar signs. Recompile the entire new request. Ambiguous
matches, incompatible scope, and changed qualifiers remain pending.
The service must resolve new names again.

As of SDK 0.2.3.dev34, delimited connectivity fields in reports also
accept native bus and dollar escapes without quotes and doubled
backslashes in generated names. This includes both owners of a shared
net query. The SDK sends the exact spelling. It never removes a slash
to guess another key. Other tasks retain their existing name grammars.

In one sheet, connectivity requests differing only by an omitted
limit versus an explicit limit of three can reuse an available packet
if every stage cites the integer limit 3. Exact selectors have priority.
The saved selectors and receipt remain intact. Every answer is projected
against its own schema. Other limits, names, ordered stages, tasks or
incomplete evidence cannot trigger this substitution.

Ordinary `StageSession.ask`, `ask_many` and work lists accept a complete
path field question such as `place to global_route setup path A/Q -> B/D,
slack and net count per stage`. No caller-supplied schema is required.
The work list also accepts one such question followed exclusively by
`same path, ...` or `同一路径，...` field questions. Offline, a list entirely
of such follow-ups needs a complete saved sheet with exactly one
verified stored path packet and matching stage identities. These
shorthands never override certified lists.

The sheet groups requested fields by the full ordered scope, exact
pins and check. It can reuse a verified wider section set in this same
scope. Conflicting projected values raise an error. Reprojection uses
the original fact packet and exposes `source_receipt`. A missing stage
blocks the comparison while independent single-stage requests remain
eligible. No query here submits an analysis or uses directed evidence
to fill a stored trace. See [examples](README.md#一条路径只写一次).

### Native pin geometry

An authorized `client.create_analysis(snapshot_id, "pin-engineering", {"name": pin})`
uses POST and allows at least 135 seconds for the service's synchronous
120-second native wait. Check the envelope, native status and
`pin.position_success` before returning coordinates. This operation is
not an idempotent submission. Do not automatically retry a lost reply.

With SDK 0.2.3.dev29 and service 0.2.2.dev17 a connected macro ITerm has
a separate recoverable form. `read_sheet` or `StageSession.ask` can recognize
`global_route getAvgXY of macro pin "top/mem/A[0]"`. A certified request
for native transformed block coordinates, parent orientation and connected
net requires a bound current stage and exactly two numeric properties
`x_um`, `y_um` and two strings `orientation`, `net`. A host may transfer a
unique approved template to another design only by changing its name slot.
The output is a `needs_analysis` plan with `operation="pin-engineering"`,
`stage` and `options.name`. It grants no permission to run OpenROAD.

After verifying the original pin, macro, snapshot and consent, save a
unique request ID before submission and persist the resulting ticket.

```python
ticket = client.submit_pin_geometry(
    snapshot_id, name=stored_pin_name, object_id=iterm_id, request_id=request_id
)
result = client.resume_pin_geometry(ticket, wait_seconds=60)
```

POST to the same route with only `name`, `object_id` and `request_id`.
Repeat an identical keyed POST after a lost reply. GET uses the same route
and the ticket fields except `snapshot_id`, with `wait_seconds` from 0 to 120.
The SDK checks scope, execution identity, original database digest, report
reference and DBU conversion. Only `available` returns the four-field
`answer`. A false getAvgXY result retains report identity with status
`unavailable`. Other incomplete jobs are `pending` or `failed`.

### Pending path calculations

From 0.2.3.dev28 a complete ordinary path field question may begin with
`重算`, `重新计算`, `recompute` or `rerun`. Same-path field questions inherit
that request. An ordered certified list can also declare a fresh native
max/min path report with a single named stage, the matching `path_check`,
exact endpoints, slack, arrival, required and ordered data pins. Only the
two endpoint slots can change. The sheet itself remains read-only.

A verified original observation can support `fresh-path` (`needs_analysis`)
even if it already has values. Only exact missing stored samples can
enable `complete-path` (`partial`). Both expose ordered `analysis_stages`
and withhold the answer. Online sheets with these pending items also bind
a service fingerprint and UTC request time. A replay never creates those
credentials. The SHA-256 must come from a trusted host separately from
the sheet. A digest alone does not authorize execution.

Use `eda_ai_client.sheet_trace.analyze_sheet_path(client, saved, receipt=sha,
item=id, mode="fresh", journal=path)` only with authorization. Use
`mode="missing"` to fill gaps, and `resume_only=True` to poll without
submission. The SDK checks the item and its projection, service, original
scopes, exact packet, and current run bindings. Stage requests are keyed
by sheet digest, mode, original snapshot, pins and check. Save a private
job file per request. A repeated explicit submission can recover a lost
reply using the same sheet. A new online sheet can start new runs. Each
authorized run is recorded before polling. A partial response cannot
supply a multi-stage answer. Only a completed observation is projected.

For multiple authorized selections use
`eda_ai_client.sheet_trace.analyze_sheet_paths(client, saved, receipt=sha,
items={"1": "fresh", "3": "missing"}, directory=private_dir)`.
Validate all selections, live bindings and existing journals before any
submission. Identical evidence and mode share a journal. Overlapping stage
sets reuse acknowledgments by the key above. `jobs` counts distinct stage
requests, including resumed runs. `results` is keyed by the selected IDs.
Use `resume_only=True` to poll and import with previously recorded tickets.
A failure during submission may leave some jobs running. Repeat the same
authorized selection to recover missing acknowledgments.

For `chip-trace --sheet FILE --receipt SHA --item ID`, choose one of
`--fresh JOB`, `--complete-missing JOB`, or `--resume JOB`. With
`--deliver OUTPUT`, a successful reply writes a new file with the
answer, run IDs, supplemental snapshot IDs, original sheet digest,
item ID and final fact receipt. Stdout has the filename, file digest,
fact receipt and status, plus `slack_change_ns` only if requested.
Keep the journal for later collection of the corresponding fact packet.

## Batch reads

SDK 0.2.3.dev17 adds `session.ask_many(questions, *, saved=None)` to both
`FactSession` and `StageSession`. Use a nonempty iterable of complete strings.
Bind results or stage snapshots once. Stage questions use the same untyped
grammar as `StageSession.ask`. Use the single-question interface for typed
output or an explicit supplement. Directed endpoint and instance power
requests can return `needs_analysis` without submitting work.

- `results` maps each distinct original question to its result, in first-seen
  order. Iterate the input sequence to reproduce duplicates. Only
  `status == "available"` delivers an answer. Keep the original question
  for partial, ambiguous or unsupported requests.
- `proofs` maps each full read receipt to its packet independently of the
  session cache. An exact read includes `receipt`. A subset retains
  `source_receipt` plus `projection.snapshot_id` and `projection.selectors`.
  Verify and derive it again using `ask_many` and the original bindings.
  Only a full response has its own receipt. A subset may have a much larger
  source packet. Keep these packets private.
- Online planning prioritizes requested summaries and reviews, and unions
  compatible metric names, stage sections and setup/hold reads. A partial
  union is never used to derive a subset. Individual requests can still
  succeed separately. Transport and integrity errors abort the batch.
- A complete read can cover fewer fields, a smaller stored path sample, or
  fewer top cells on exactly the same layers. Hotspots can supply a rank
  without overlaps. A rank alone cannot answer a placement question.
  Stages, snapshot roles, comparison direction, timing filters and sample
  limits still apply. No implicit cross-batch reuse or new analysis occurs.
- Any supplied `saved` mapping, including `{}`, disables reads. All supplied
  packets are replayed against their keys and the active bindings, even if
  unused. Conflicting receipts for one request are rejected. A missing
  compatible read returns `needs_investigation`. Keep trusted receipt keys
  or an independent digest of the archive. Integrity requires a trusted
  reference. Rebinding via `StageSession.from_run` itself uses the network,
  so retain explicit stage IDs for offline use.

## ChipEvolve Facts v1 · optional read-only function

`FactSession.from_results(client, result, candidate=None)` accepts explicit experiment mappings containing `snapshot_ids` keyed by orfs, opensta or opendb. Existing sessions binding the exporter names directly can also use ask. Conflicting aliases fall back to investigation. The inferred session aliases are metrics, timing, physical and their candidate-prefixed counterparts such as candidate.metrics. Declared run and design IDs must match returned proof scopes, including during replay. `session.ask(question)` accepts a closed bilingual vocabulary and only calls the service for a complete request. Unrecognized or ambiguous requests return `needs_investigation` without a receipt. Two bound runs require an explicit comparison. The CLI also accepts `--result`, optional `--candidate` and `--ask`.

`compile_question(question, baseline, candidate=None)` accepts mappings from domain to alias or ID. It returns call arguments or None. `prepare_evidence(question, scopes, stage=...)` suggests at most one initial read for a compound request. The host must bind the actual stage for the requested domain. These suggestions can cover part of a question and must never be passed off as final answers. Neither function performs I/O.

Use `FactSession(client, {"alias": "snapshot-id", ...}).tool()` as a single Responses-style function, or pass its `parameters` schema to a different host. It is independent of the legacy catalog. Bind the aliases in the host. Pass the parsed argument object to `session.call`. It accepts `snapshot` (a bound alias), `task`, and only the applicable fields below. Optional cross-snapshot arguments are also aliases. There is no automatic execution, provider SDK, authentication store or persistent service in this client.

| Task | Required | Optional | Output boundary |
| --- | --- | --- | --- |
| pin_counts | members | — | Native SIGNAL pin directions of 1–10 distinct instances in request order. A JSON array in the SDK, encoded as JSON text on the wire |
| receivers | name | limit | All load pins, distinct owning receivers, complete union, first and last names. Ports excluded from owner count |
| fanout / largest | — | limit | Whole SIGNAL net load ranking or all placed box areas, descending |
| nearest | name | limit | Nearest other placed instances by bbox-center Manhattan distance |
| turnover / movement | to, also name for movement | — | Within one run. Exact-name instance changes or signed placement differences |
| path_map | — | check, physical, group, corner, startpoint, endpoint | Worst stored path with native owners and boxes |
| peak_load / path_review | startpoint, endpoint, also check for path_review | physical, group, corner, check | One exact stored data section. Peak net and load count or delay, extrema and physical footprint |
| path_history | check, startpoint, endpoint, to | via, corner, group | Exact endpoints, unique within each of two or three stored stages |
| net_history | name, to | via | Same native net name. Changes in connected loads and drivers |
| directed | endpoint, check | timing | Explicitly bound endpoint analysis of the primary snapshot. Omitting timing yields no numerical answer |
| metrics | names | corner, scene | Exact canonical values and units in one snapshot |
| critical | — | check, limit, endpoint, startpoint, group, corner | Minimum slack and adjacent data-path delay increments in a stored sample |
| instance | name | — | Master, µm geometry and pin/net counts |
| net | name | limit | Driver/load counts and bounded pin examples |
| profile | — | Same as critical | Critical fields plus maximum reported data-point slew and load in ns and fF |
| pair | name, with_instance | limit | Placed bbox-center Manhattan distance and indexed shared SIGNAL nets |
| review | timing, physical, to, to_timing, to_physical | names, check | Comparability-checked metric deltas, individual sampled minima, endpoint name differences and instance changes |
| inventory | — | — | Indexed counts checked against native declarations |
| changes | to | limit | Added, removed and changed masters by unique exact instance name |
| compare | names, to | corner, scene | Observed candidate minus baseline deltas for comparable rows |
| summary | timing, physical | names, check, corner | Metrics, critical paths and inventory of a common database, design, revision and run |

`names` is an array of canonical names from the schema. `limit` is 1–10, default 1 per check or 3 for examples. `check` is setup (default), hold or both. Summary defaults to WS, WNS, TNS, HOLD_WS, AREA and POWER_TOTAL. WS preserves positive slack. WNS is clipped at zero. Timing values with suffix `_ns` are in nanoseconds. Cell increments connect adjacent data points having the same nonempty original instance name. Other adjacent arrival differences are classed as wire. No path in a stored sample does not establish absence in the design. Do not treat incomplete inventories as proof of removal. Do not infer causes or acceptance from observations.

The model result contains `snapshot, task, status, missing, answer, receipt`. Inspect status and missing fields before claiming coverage. The host obtains a verified full response in that same HTTP request and retains the latest 32 receipts by default. `session.proof(receipt)` returns a copy. Persist that JSON and its receipt independently for offline `session.replay(packet, receipt=...)`. Retain original sources when source-byte verification is required. Full proofs can include proprietary paths, object names and conditions. Treat them as design data.

Direct Python callers use `client.facts(snapshot_id, task, **options)` with exact IDs and optionally `receipt=...` to pin a repeated read. The SDK sends one `GET /snapshots/{id}/facts?task=...&detail=full` with comma-separated names. HTTP `detail=compact` omits the proof and keeps the same receipt. The v0.2 envelope reports tool `engineering_facts`, with v1 packet data. The SHA-256 covers the UTF-8 encoding of exactly `version, scope, snapshot_id, selectors, answer, missing_fields, proof` from data. Use Python JSON sorted keys, separators (comma, colon), ensure_ascii=False, allow_nan=False. Selectors omit detail. Evidence references use registered artifact IDs and SHA-256 plus locators. A proof entry's `same_conditions_as` points to another entry's `evaluation_conditions`. Integrity checks do not authenticate the service. `partial` indicates specific gaps. Invalid options raise ValueError before a model request leaves the SDK. Invalid scope, HTTP and integrity failures raise EdaAiError for service responses.


Breaking changes from 0.1: all Data Foundation SDK methods return the service envelope, including list_designs and get_instance. get_instance returns data.entities/data.target rather than a client-built flattened instance. get_net_context defaults to exact name; use by="object_id" for an ID. list_runs no longer accepts stage: execution status belongs to Execution Foundation, stage snapshots to Data Foundation. No client-side grouping, name matching, metric ownership lookup or per-run stage requests.

New tools: resolve_scope and get_object_context (15 published tools total). resolve_scope accepts snapshot/design/revision/run/stage and origin=flow|query|all. Zero matches is not_found; multiple matches is partial with candidates and missing=[unique_snapshot]. Selection is never implicit latest. Exact object resolution is at /snapshots/{id}/resolve-object. Metrics at /snapshots/{id}/metrics enforce the owning run in one request.

Data Foundation responds with contract_version=0.2, tool, scope, status, missing, data, evidence, limitations. Missing/ambiguous targets are not substituted. HTTP errors raise `EdaAiError` with the HTTP `status` and the decoded JSON `payload` when present. Business partial/not_found with HTTP 200 pass through unchanged. Consumers must inspect status before using data. SDK requires the 0.2 Data Foundation; services need not import the SDK.

Execution methods list_runs/list_artifacts retain their execution catalog shape; raw artifacts are bytes. HTTP encoding and these documented transport projections belong here. Execution and data are distinct catalogs: a queued execution may have no imported snapshot.

The detailed fact vocabulary below remains applicable; the 0.2 changes above supersede old client-specific projections.

# EDA-AI Data Interface — CONTRACT v0.2

状态：**0.2 独立项目契约** · 更新日期 2026-10-08。历史 EDA 事实词汇保留，当前服务行为以下述边界为准。
本文件是外部调用方唯一需要读的接口规范。它规定"模型看到什么"，不规定我们内部怎么实现。

> 变更规则：新增字段/新增 tool 属于向后兼容，允许；改变已有字段含义、删除字段、改变状态枚举属于破坏性变更，必须提升 `contract_version`。

---

## 0. 服务边界

Data Foundation 只回答 **结构化 EDA 事实**。它不诊断、不建议、不解释"为什么"。
所有数据来自原始 artifact。**每一类记录与 evidence 的关系必须按实情读，不能一概而论**：

| 记录类型 | 带 evidence？ | 说明 |
|---|---|---|
| `timing_paths` / `timing_points` | ✅ | 指回**它自己来自的那份** OpenSTA 报告（文件内 path 序号 + point 序号）；point 另有一条指向 `dbnetwork_map.json`（它的 `pin_id`/`net_id` 来自那里） |
| `physical_context`（markers） | ✅ | 指回 `inputs/design.odb` |
| `observations` / canonical metrics | ✅ | 指回 `inputs/stage.json` 或 ORFS 报告 |
| `stages` | ✅ | 指回该 stage 的来源文件 |
| **`entities` / `relations`** | ✅ | **紧凑引用**：记录只带 `source_ref` + `locator`，快照级的 `source_catalog.json` 持有 artifact 描述；入库时展开成完整 evidence（见 §3.1），**不逐行复制元数据** |

**§3.1 紧凑来源引用（entities / relations 用的就是这个）**

一条记录只需说"我从哪来"，不需要把 artifact 的五个字段抄一遍（百万行会重复百万次）。所以：

```json
{"object_id": "inst:1", "kind": "instance", "name": "_479_",
 "source_ref": "opendb:route", "locator": {"native_id": "1"}}
```

```json
// query-data/source_catalog.json —— 每个快照一份
{"schema_version": 1,
 "refs": {"opendb:route": {"artifact_kind": "raw_design_database",
                           "logical_path": "inputs/design.odb",
                           "source_type": "opendb",
                           "detail": {"tool": "opendb", "stage": "route"}}}}
```

规则：
1. `source_ref` **只在同一快照内唯一**（目录就在快照里），所以引用可以很短；
2. `locator` **只在能精确定位时出现**（如 ODB 的 `native_id`、pin 的 `pin_id`），**不猜**；
3. **入库时**由快照目录展开成完整 evidence（`artifact_id`/`sha256`/`run_id`/解析方式一并给出），
   所以调用方看到的仍是一致的 evidence 形状；`source_ref` 本身保留在记录上，便于看出"同一来源"；
4. 已经有完整 evidence 的记录（如 `markers.jsonl`）不会被覆盖。

**两个已声明的取回限制**（不是"能取回"的反例，而是**取回通道**的限制）：

1. **整件下载上限为 4 MiB**。对于更大的 artifact，`materialize_artifact(run_id, artifact_id, destination)`
   通过 Execution Foundation 的分块接口写入目标路径旁的临时文件。核对 `size_bytes` 和 `sha256` 后，
   SDK 原子替换目标文件并返回 `path`、`size_bytes` 和 `sha256`。
2. **模型/调用方不应把"指针存在"当成"事实已验证"**：验证要真的按指针取字节、核对 sha256、再找事实
   （本仓库的 `evidence/B/check_evidence_recoverable.py` 就是这么做的，且**无法验证时返回"无法验证"而不是通过**）。

调用方式（同一套语义，三种壳）：HTTP JSON（当前可用）、Python client（阶段 C）、JSON tool schema（阶段 C，供 function calling）。

- 当前地址：`http://127.0.0.1:8860`
- `contract_version`: `"0.2"`
- 所有响应 `Content-Type: application/json`，UTF-8。
- **永远不返回宿主路径。** 文件只以 artifact identity + logical path 出现。

---

## 1. 通用响应信封

除 `/health` 外，每个 tool 返回：

```json
{
  "contract_version": "0.2",
  "tool": "get_timing_path",
  "scope": {
    "design_id": "gcd",
    "revision_id": "native-reproduction-20260929",
    "run_id": "run-aebb41c…",
    "snapshot_id": "gcd-nangate45-native-route-20260929",
    "stage": "route"
  },
  "target": {"type": "timing_path", "id": "path:0"},
  "status": "available",
  "missing": [],
  "data": { },
  "evidence": [ ],
  "limitations": [ ]
}
```

| 字段 | 语义 |
|---|---|
| `scope` | 该回答覆盖的事实边界。缺字段表示"该维度未声明"，不是通配。 |
| `target` | 这次查询指向的对象；`id` 一律是服务返回过的 ID，不接受文件名或路径。 |
| `status` | 见 §2。**必填。** |
| `missing` | `status != available` 时给出缺失字段名列表；`available` 时必须为空数组。 |
| `data` | tool 专属结构，见 §4。 |
| `evidence` | evidence 引用数组，见 §3。无来源时必须是显式的 unavailable 条目，不能省略。 |
| `limitations` | 影响可解释性的已知边界（例如"该快照无 corner"，"geometry coverage = partial"）。 |

**禁止行为**：用 `0`、`null`、空字符串或省略字段来代表"数据不存在"。数据不存在必须走 `status` + `missing` + `reason`。

---

## 2. 状态枚举（封闭集合）

| status | 含义 | 调用方应如何理解 |
|---|---|---|
| `available` | 请求的事实完整存在且已解析 | 可当事实使用 |
| `partial` | 部分存在；`missing` 列出缺的维度 | 只能用存在的部分；缺的部分不得推断 |
| `unavailable` | 该事实不存在于当前快照 | **必须拒绝作答**，不得用相邻数据代替 |
| `truncated` | 结果被分页截断 | 用 `next_offset` 继续；不得当成"这是全部" |
| `not_found` | 请求的 target ID 不在该快照 | 与 `unavailable` 区分：这是"问错了对象" |
| `incomparable` | 两个 scope 不能按同一口径比较 | 不得输出差值 |

每个"非 available"必须携带 `reason`（简短、机器可读的英文短语）与 `required_for`（缺少它会挡住哪个能力）。示例：

```json
{"status": "unavailable", "reason": "analysis corner is missing",
 "required_for": "cross_stage_timing_comparison", "missing": ["corner"]}
```

---

## 3. Evidence 表示（每条事实的来源引用）

```json
{
  "record": {"record_type": "timing_points", "record_id": "path:0:point:1"},
  "artifact_id": "art-d3c57c1f3e5f4a40b01c3e12a55499bd",
  "run_id": "run-aebb41cc1ca4424bb08e6a80c5a7b4e9",
  "attempt_id": "attempt-0df80694cb95472fbe3a8b5d4dca902e",
  "sha256": "51400c0548106c97605d8ea8c182c89e36af4f5652833dcf35d1ffd81d737e4b",
  "logical_path": "query-data/timing_report.json",
  "source_type": "json",
  "artifact_kind": "raw_flow_metadata",
  "category": "raw_flow_metadata",
  "detail": {"field": "metrics.finish__timing__setup__ws"},
  "resolution": "exact_path",
  "stage": "finish",
  "size_bytes": 3133
}
```

**字段名以本块为准**（服务实际发出的就是这些）：`resolution` 表示引用绑定情况
（`exact_path` 等），`detail` 是来源内的定位信息，`category`/`source_type` 说明来源类型。
`parser`（解析器 id/版本）目前**不在** evidence ref 里——M7/Q7 需要它，已记为 Phase 1 缺口。

规则：

1. **`resolution: "unavailable"` 是合法且有意义的返回值。** 当来源无法绑定到已登记的 artifact 时：
   ```json
   {"resolved": false, "status": "unavailable",
    "reason": "source artifact is not registered in this snapshot",
    "artifact_kind": "raw_timing_report", "logical_path": "query-data/timing_report.json"}
   ```
2. **禁止 placeholder 充当 identity。** `"timing-report"`、`"orfs-metadata"` 这类占位字符串不得出现在 `artifact_id`。
3. `locator.kind` ∈ `line` | `json_pointer` | `path_index` | `field` | `none`。
4. 每个含数值的 fact 至少有一条 evidence；没有证据的事实返回 `status: partial` 且 `limitations` 说明。
5. 任何返回都能用 `artifact_id` + `run_id` 去 Execution Foundation 取到原始字节并校验 `sha256`。

---

## 4. Tools（0.2 共 15 个）

`scope`/`status`/`missing`/`evidence` 字段全部适用，下表只列各自特有的入参与 `data`。

### 4.1 `list_designs()`

`data.designs[]`: `{design_id, revisions[], run_count, latest_run_at, snapshot_count}`

### 4.2 `list_runs(design_id?, status?, limit, offset)`

返回 Execution Foundation 的 run 数组：生命周期、设计、插件及时间。SDK 单次 HTTP 请求传递过滤与分页；没有 snapshot_ids 合并，也没有 stage 过滤。数据阶段通过 Data Foundation 的 run summary 查询。

### 4.3 `get_run_summary(run_id)`

`data`: `{run_id, snapshots[]}`；每个元素是 `{snapshot, coverage, record_counts, run_summary}`——
`snapshot` 是快照元数据（含 `snapshot_id`/`design_id`/`stage`/`created_at`），
`record_counts` 是各类记录数（`entities`/`relations`/`timing_paths`/`timing_points`/`physical_context`/`observations`），
`coverage` 是每类解析状态，`run_summary` 是该快照所属 run 的摘要。（字段名是 `record_counts`，不是 `counts`；
run 级的 `design_id`/`status` 目前只在 `snapshot`/`run_summary` 里，见 NEXT 的 M1 条目。）

### 4.4 `get_stage_summary(snapshot_id)`

`data`: `{snapshot, coverage, record_counts, run_summary}`——`snapshot` 内含
`snapshot_id`/`design_id`/`revision_id`/`run_id`/`stage`/`created_at`，`record_counts` 见 §4.3，
`run_summary` 是该快照所属 run 的摘要。
`coverage` 是**每类数据的解析状态**：`parsed | partial | unsupported | absent`，逐类给出（instances/pins/nets/location/geometry/routing/timing/metrics/parasitics/congestion/drc）。

### 4.5 `list_artifacts(run_id, kind?)`

`data.artifacts[]`: `{artifact_id, logical_path, kind, size_bytes, sha256, category, stage}`

### 4.6 `get_metrics(run_id?, snapshot_id?, stage?, name?, limit, offset)`

**Canonical metrics（v0 封闭集合）**：`WNS`、`TNS`、`AREA`、`POWER_TOTAL`、`RUNTIME`、`INSTANCE_COUNT`、`SETUP_VIOLATIONS`。

每条 canonical metric：

```json
{
  "name": "WNS",
  "value": -0.04544,
  "unit": "ns",
  "stage": "finish",
  "analysis": "setup",
  "corner": "default",
  "canonical": true,
  "authoritative_source": "orfs_metadata",
  "raw_key": "finish__timing__setup__ws",
  "artifact_id": "art-…",
  "status": "available"
}
```

`data` 另有 `canonical_names`（封闭集合本身）与 `canonical_names_available`（**本次响应 scope 内**声明为
`available` 的名字；带 `stage`/`snapshot_id`/`name` 过滤时随之收窄——不要再把它读成"整个 run 的可用名"）、
`units_declared`、`filters`。

规则：

1. **每个 canonical metric 必须声明 `authoritative_source`。** 同名数值来自不同来源时，非权威来源只作为普通 observation 列出，不得覆盖权威值。
2. 其他 ORFS/report 字段**不进入 canonical 集合**，只在 `data.raw_metrics[]` 里以**原始 key** 出现，并带 `"canonical": false`。它们不参与 `get_metrics(name=...)` 的按名查询。
3. `unit` 缺失 → `status: unavailable`（不得隐含单位）。`corner` 未由来源声明时**不得静默省略**：保留数值，但该行必须带 `corner_status`——来源声明了就是 `"declared"` 并给出 `corner`，没声明就是 `"not_declared"` 且 `corner` 为 `null`（同时 `reason` 说明）。理由：ORFS 的 run 级报告本就不声明 corner，若按 `unavailable` 处理会让**整个 canonical 指标面不可用**，那是拿诚实换可用性；显式声明可以让两者同时成立。
4. `AREA` 单位为 `um^2`，`POWER_TOTAL` 为 `uW`，`RUNTIME` 为 `s`（以 ORFS 原始 JSON 为准；不一致时以原始为准并在 `limitations` 记录）。

### 4.7 `get_timing_paths(snapshot_id, check?, sort?, order?, limit, offset)`

`data.timing_paths[]`（摘要，不含 points）：`{path_id, startpoint, endpoint, slack, required_time, margin, unit, analysis, check, corner, group, point_count, path_identity:{basis, native_path_id?}}`

- **没有 `delay` 字段**：OpenSTA 的 `report_checks -format json` 在 check 级**不声明** delay（只有 `data_arrival_time`/`required_time`/`slack`/`margin`），
  所以早期文档里的 `delay` 是**幽灵字段**，实现只能填 `null`——这违反"不得用 null 冒充缺失"，已从契约移除。
  路径级的 `data_arrival_time` 目前**没有**被索引（见 NEXT），时间事实在 point 级完整可查（`arrival`/`required`/`slew`/`load`）。

### 4.8 `get_timing_path(snapshot_id, path_id, include?: "summary"|"points"|"context")`

`data`: `{timing_path, timing_points[], analysis_context, availability}`

- `timing_points[]` 顺序即 `ordinal`；每点：`{point_id, ordinal, pin_name, instance_name, net_name, cell_name, arrival, required, slew, load, capacitance, clock, pin_id, instance_id, net_id, mapping_status, mapping_basis, evidence[]}`
- `mapping_status` ∈ `mapped | unmapped`。`unmapped` 表示 STA→OpenDB 原生桥没有给出对应对象，**不得用名字猜**。
- `analysis_context`: `{design, revision, run, snapshot, stage, analysis, check, corner, unit, status, missing[]}`，缺任一关键字段则 `status: unavailable`。
- `include=context` 时额外附 `objects[]`（沿 ID 展开的实体）与 `physical_context[]`。
- `detail`（`summary` 默认 / `full`）：summary 只保留**目标对象**的 geometry/routing 与 pack 级 evidence，
  邻居保留身份、计数与 bbox；`timing_context.points[*].evidence` 在 summary 下省略（pack 级 evidence 与
  `/timing-paths/{path}/points` 仍完整）。full 返回未投影的完整 pack。
- `relation_limit`（默认 200，`0` = 不限）：context pack 合并的关系上限，**两种 detail 下都生效**。
  触顶时返回 `relations_truncated: true`、`relations_total`，并往 `limitations[]` 追加一条 truncated 记录 ——
  一条 12 点的 ibex 路径上下文会合并 401 条关系，调用方必须能设上限、也必须被告知被截断。

### 4.9 `get_instance(snapshot_id, name)`

`data`: `{scope, target, entities[], physical_context[], relations[], ...}`；目标实体在 entities 中由 target.id 指定。SDK 透明返回信封。
- `name` 为索引中的精确名（或 hierarchical name）；命中 0 条 → `not_found`，命中 >1 条 → `partial` 并全部列出（不静默取第一条）。
- 实体的 master/cell_type、属性和物理覆盖依赖来源，字段缺失不代表有完整物理证据。

### 4.10 `get_net_context(snapshot_id, net, by="name"|"object_id")`

`data`: `{target, entities[], relations[], physical_context[], observations, timing_context?}`
（`entities` 是**该 net 及其关系端点**的实体列表，不是单独的 `connected_entities` 字段；`target` 同时镜像在信封层。
 evidence 在信封层，见 §7。）

### 4.11 `get_physical_context(snapshot_id, object_id)`

`data`: `{physical_context: {object_id, snapshot_id, instance_name, x, y, bbox, layer, geometry[], routing[], identity, evidence[]}}`
（记录**嵌在 `physical_context` 下**，不是直接放在 `data` 上——这是服务的实际形状，按真实响应更正。
 注意：**没有** `kind` / `coverage` 字段；`x`/`y` 由 adapter 的 marker 提供，ingest 曾经把它丢掉，
 已修（`ingest.py`），但**已导入的快照要重新导入才会带上**——见 NEXT 的迁移步骤。`bbox` 为 `null`
 表示该对象没有 bbox（例如 pin 只有 master 坐标系的 geometry），不是 0。）
- `geometry[].geometry_type` ∈ `rect | polygon | wire_segment | via`；via 保留 `bottom_layer`/`top_layer`/`cut`，不得退化成矩形。
- `routing[]` 只含该 net 的 segment/via；`coverage` 表明 geometry 是否 `partial`。
- `detail`（`summary` 默认 / `full`）语义同上；`get_instance` 与 `get_net_context` 都接受它。

### 4.12 `get_evidence(snapshot_id, record_type?, record_id?, artifact_id?, limit, offset)`

- `record_type` 用**复数表名**（`entities` / `relations` / `timing_paths` / `timing_points` / `physical_context` / `observations` / `stages`），
  不是单数对象名——Phase 6 的模型实测时要靠猜才发现这一点，所以写进契约。
- **列表在信封层**：`evidence[]` 是信封字段（见 §7），`data` 里是分页计数；这个 tool 的 `count` 按 §5 的唯一例外返回 `null` + `count_status: "unavailable"`。

信封 `evidence[]`（本 tool 的 evidence 引用在信封层，见 §7）: §3 的引用对象；可按 record 或 artifact 过滤。

- **整快照索引也支持 `record_type` 过滤**（只给 `record_type`、不给 `record_id` 时）：响应会带 `filters.record_type`，
  并且**只扫这一类**，不再从头扫整个索引。若给了未知的 `record_type`，返回空页 + `missing: ["record_type"]` +
  `note` 说明，**绝不静默当成"不过滤"**。
  （此前客户端在缺 `record_id` 时会**丢掉** `record_type`，调用方以为过滤了其实没有——已修。）

### 4.13 `read_evidence(snapshot_id, record_type, record_id)`

给一条记录的 evidence，**返回它指的那一小片原始内容**，而不是整份 artifact。

该接口适合查询单条事实的来源，例如从 ibex 的 `dbnetwork_map.json` 中查一个 pin。
接口在导入时**保留 bundle 里本来就有**的 JSON 成员（`timing_report.json`、`timing_report_hold.json`、
`dbnetwork_map.json`），于是切片**不需要任何下载**，4 MiB 上限对它不适用。

```json
{"status": "available",
 "data": {"snapshot_id": "…", "record_type": "timing_points", "record_id": "path:12:point:1",
          "available": 2, "returned": 2,
          "fragments": [
            {"artifact_id": "art-…", "logical_path": "query-data/timing_report_hold.json",
             "sha256": "…", "detail": {"path_index": 0, "point": 1}, "status": "available",
             "fragment_path": "/checks/0/points/1", "fragment": {…}},
            {"artifact_id": "art-…", "logical_path": "query-data/dbnetwork_map.json",
             "sha256": "…", "detail": {"pin_name": "input155/A"}, "status": "available",
             "fragment_path": "/input155/A", "fragment": {…}}]}}
```

规则：

1. **切片规则按 evidence 自己的定位器**，不按记录类型猜：`detail.path_index`（±`detail.point`）切时序报告；
   `detail.pin_name` 切映射表（该表以 **pin 名**为键）；`locator` 里的 `native_id`/`pin_id` 用于指认对象。
2. **取不到就是取不到**：该 artifact 不是 JSON 片段来源（如二进制 `design.odb`）或切不出来时，
   该条 `status: "unavailable"` 并给出**原因**——**绝不用别的东西顶替**。
3. **自带来源身份**：每条片段都带 `artifact_id` / `logical_path` / `sha256`（以及 `source_sha256`），
   调用方可以自己核对；`fragment_path` 是可读的定位串（JSON 指针风格）。
4. `available`/`returned` 分开报：一条记录可能指向两个来源（时序点就是这样），可能一个可取、一个取不到。

### 4.14 排序与取前 K（`sort` / `order` / `limit`）

**为什么有它**：V2 实验量出来的事实 —— 问"最差 5 条 setup 路径"，**枚举**的模型答对但读了 52.6 MB / 2529 次调用；
被要求"最小上下文"的模型省了 65%，却**答错了那 5 条**，因为**当时接口没有办法排序**。
所以"排名"必须是**接口能力**，而不是对模型的道德要求。

```
GET /snapshots/{id}/timing-paths?check=setup&sort=slack&order=worst&limit=5
GET /snapshots/{id}/timing-points?sort=slew&order=worst&limit=1
```

规则：

1. **`order=worst` 的方向由指标决定，不是固定的**：`slack` 是预算，最差 = **最小（最负）** → 升序；
   `slew` / `load` / `arrival` 是幅值，最差 = **最大** → 降序。（第一版把 worst 一律当升序，
   结果"最差 slew"返回了 slews = 0 的时钟根 —— 这就是为什么方向必须写死并被检查。）
2. **响应必须声明排序**：`sorted_by` / `order` / `ordered`（`ascending|descending`）/ `worst_means`。
   调用方可以**信任前 K**，不必自己再排一遍。
3. **不认识的 `sort` 字段一律拒绝**（`ValueError`），不静默忽略 —— 否则"排序"变成本地假象。
4. 排序键缺失的行**永远排在最后**（两个方向都如此）：没有 slack 的路径不是"最差路径"。
5. 与 §5 一致：`limit` 小于总数时**必须** `truncated: true` 并给出 `next_offset`。

---

## 5. 分页与规模

所有列表类 tool 必须返回：

```json
{"count": 100000, "returned": 100, "limit": 100, "offset": 0,
 "truncated": true, "next_offset": 100}
```

规则：

1. `count` = **匹配总数**（不是本页条数）；`returned` = 本页条数。
2. `truncated: true` ⇔ `offset + returned < count`；此时 `status` 为 `truncated`（若本页确实截断）。
3. 对象级查询（`get_instance` / `get_net_context` / `get_physical_context`）**不接受全表扫描语义**：必须按索引精确命中该对象及其直接关系，与库里总记录数无关。
4. 服务端默认 `limit=100`，上限 `10000`。任何超过上限的请求返回 400，不静默截断。
5. **例外：`get_evidence` 的整快照索引。** 该索引可能极大（ibex 约 19 万条；一次响应曾达 95 MB / 10.5 s）。
   服务端对它流式扫描并取满一页即停，因此 `count` 为 `null` 且
   `count_status: "unavailable"`、`count_reason` 说明原因，`truncated` 与 `next_offset` 照常给出。
   指定 `record_type` + `record_id` 的定向查询不受影响，仍是完整的。

---

## 6. 身份（identity）

每个对象同时暴露三层：

```json
{
  "object_id": "inst:587",
  "identity": {
    "native_id": "587",
    "canonical": {"design_id":"gcd","revision_id":"…","kind":"instance","hierarchical_name":"clkbuf_0_clk"},
    "canonical_basis": "scoped_name",
    "matching_status": "candidate",
    "structural_fingerprint": null
  }
}
```

- `canonical_basis` ∈ `native_exact` | `structural_verified` | `scoped_name` | `unresolved`。
- `matching_status` ∈ `deterministic` | `candidate` | `ambiguous`。
- **同一快照内**的 `object_id` 是权威；**跨快照**匹配只有在 `canonical_basis != scoped_name` 时才可当作同一对象。`scoped_name` 只能作为候选，必须在响应中保留该词。
- 跨 stage/run 比较在 `analysis/check/corner/unit` 不一致时返回 `incomparable` + `reasons[]`，**不得输出差值**。

---

## 7. 版本与实现状态

| 部分 | 本文件状态 | 当前实现 |
|---|---|---|
| 通用信封 / 状态枚举 | 冻结 | **已实现**。除 `/health` 外每个路由都返回 `contract_version`/`tool`/`scope`/`status`/`missing`/`data`/`evidence`/`limitations`；状态由 payload 推导（`not_found` 目标不存在、`truncated` 分页或被 `relation_limit` 截断、`partial` payload 自报不可用、`unavailable` 无法作答）。注意两点：`scope`/`target` 对 context pack 是**镜像**（pack 本身仍保留），`evidence`/`limitations` 是**上提**到信封（各 tool 的 `data` 里不再重复；§4.12 的列表即信封的 `evidence`）。 |
| Evidence 表示 | 冻结 | 已实现，但**字段名与 §3 不完全一致**：实际发出 `artifact_id / artifact_kind / attempt_id / category / detail / logical_path / resolution / run_id / sha256 / size_bytes / source_type / stage`；§3 写的 `locator`、`parser`、`resolved` 未发出（对应物分别是 `detail`、`category`/`source_type`、`resolution`）。 |
| 分页信封 | 冻结 | **已实现**：`/timing-paths`、`/metrics`、`/evidence`、`/observations` 均返回 `count/returned/limit/offset/truncated/next_offset`；`count>10000` 拒绝。 |
| 15 个公开工具 | 0.2 | DF 拥有 `/designs`、`/scope`、对象解析和指标业务。`list_runs/list_artifacts` 查询 EF，后者的 kind 过滤也由 EF 执行；SDK 不做分组/匹配/归属判断。 |
| 未知 target 的表示 | 冻结 | **已实现**：目标不存在时返回 HTTP 404 且 body 是信封，`status: "not_found"`（`error_envelope`），不再是把 KeyError 的 repr 塞进 `error` 字段。Q8-02/Q8-05 两道题在考它。 |
| Canonical metrics 封闭集合 | 冻结 | 阶段 B 实现 |
| 对象级查询不做全表扫描 | 冻结 | 阶段 A 实现（SQL 谓词 + 表达式索引） |

消费者应显式依赖 0.2 契约，检查信封状态和具体证据覆盖。后续破坏性变更提升版本；新增能力先通过契约与实际 HTTP 验证。

## 8. 0.2 新增入口与证据身份

`resolve_scope(snapshot_id?, design_id?, revision_id?, run_id?, stage?, origin="flow"|"query"|"all")` 调用 `GET /scope`，唯一命中返回 data.snapshot；零或多命中分别为 not_found/partial，后者返回候选，不隐式取最新。

`get_object_context(snapshot_id, kind, name? , object_id?, detail, relation_limit)` 调用 `GET /snapshots/{id}/resolve-object`。name 与 object_id 必须且只能提供一个；kind 为 instance/net/pin。

已注册源的 artifact_id/run_id/sha256 指向实际文件。resolution=bundle_member 时 sha256 属于容器 ZIP，nested_path 指包内成员；来源声明成员哈希时独立保留 member_sha256。不得把 ZIP 哈希称为报告哈希。已注册的精确报告路径优先匹配；声明与注册哈希冲突时 resolution=hash_mismatch，不绑定权威 artifact。

`get_timing_paths(..., detail="summary"|"full")` 保持 limit/offset；summary 省略行级来源，full 保留每条路径 evidence。需要证据归属的 Agent 应显式请求有界 full，不把 envelope 的去重来源随意分配给每条路径。

### Rich read extensions (SDK 0.2.1, wire contract 0.2)

| SDK method | HTTP route | Contract |
|---|---|---|
| `query_objects` | `GET /snapshots/{id}/objects` | Filtered whole-domain count; offset/limit never redefine scope; explicit region units. |
| `get_relationships` | `GET /snapshots/{id}/objects/{object}/relationships` | Explicit relations and endpoint identities; count/paging and missing endpoints. |
| `get_net_engineering` | `GET /snapshots/{id}/nets/{net}/engineering` | Native load/driver counts with connectivity availability; lists are paged. |
| `get_path_engineering` | `GET /snapshots/{id}/timing-paths/{path}/engineering` | Cell/net path increments, calculation domain and sources. |
| `read_evidence` | `GET /snapshots/{id}/records/{type}/{record}/fragments` | Raw fragments with registered artifact hash and logical locator; missing bytes are explicit. |

Reads do not create EDA tasks. Analysis submission/import uses explicit operations.
The SDK passes status, units, coverage, evidence and pagination unchanged; the service owns all calculation.

`read_query(path, parameters)` supports documented DF read extensions without adding
business logic to the SDK. The path must be local and separate from query parameters.
`read_batch(requests, bindings)` sends the public read-only `POST /query` batch contract.
Analysis submission is a separate operation, never an option that silently executes during a read.

## Cross-experiment comparisons (additive extension)

`read_query` supports `/snapshots/{baseline}/compare/{candidate}/timing-paths/{path}`
with `to_path_id` and `mode=experiment`, and the corresponding `/metrics` route
with an exact `name`, optional `scene`, and `mode=experiment`. The existing
`mode=stage` default keeps its same-run/revision prerequisites.

Experiment mode preserves both immutable identities and checks design, view,
check, corner and unit before returning matched-path deltas. It includes arrival,
required time, slack and available margin/CRPR values. `input_conditions` reports
registered database, netlist, constraints, library and parasitic SHA identities as
`same`, `changed`, or `unknown`. An unknown source is never considered equal.
`COMPARABLE` describes observed values under the stated prerequisites; it does
not establish fixed physical evaluation conditions or a unique causal explanation.
Changed constraints, library or RC must remain explicit in the caller's answer.
HTTP and SDK `read_query` return the same envelope and limitations.

## Stage reports and explicit endpoint analysis

Use one stage name per primary snapshot. `StageSession.ask` accepts bounded short questions. Unbound stages or unrecognized requests return `needs_investigation`. For programmatic requests use `session.inspect(arguments, schema=shape)`. Bind `snapshot`, `to` and optional `via` to stages. Results preserve the requested order. Missing stages, unknown fields and clipped lists cannot satisfy a request for complete data. Limits are 1–10 and only affect returned rows. Never use results with a status other than `available` as completed answers.

For trusted, canonical English reports `session.report(question, shape)` proposes a familiar operation from the requested fields and extracts explicit slots from the text. The host must already know that the field definitions, ranking rules, units and population agree with the canonical reports. This helper uses a limited vocabulary and cannot validate arbitrary additional instructions in prose. Keep free-form questions on `ask` or send them to investigation. The tool checks a subset of JSON Schema with object properties, required keys, closed objects, arrays with items, and primitive types. It emits every requested property. A receipt covers the unprojected packet. The optional `evidence_ids` field contains this packet digest. Reapply the same projection when auditing the rendered answer.

To obtain an endpoint supplement on an execution-enabled service, call `client.submit_endpoint(parent_id, to_pin=name)` only after authorizing execution. Save the returned ticket. Poll the same ticket with `client.resume_endpoint(ticket, wait_seconds=30)`. To import its successful result, pass `import_result=True` explicitly. A timeout does not cancel the underlying job. Bind the returned snapshot ID as a supplement only after successful import. The check selects setup or hold in the directed report. It does not enumerate all possible paths tied at the endpoint.

## Stage inspections

`StageSession` requires distinct, bound primary stages. It checks each cited stage against the binding and keeps the full proof by receipt. `--question-schema` exposes only `ask_chip(question)`. Pass its argument unchanged to `--ask` or `session.ask`. A host can also call `ask` before scheduling a model turn. Examples in an unresolved response are syntax hints. Never substitute them for the request.

| Read | Question example | Contract |
| --- | --- | --- |
| `critical_review` | `global_route review the worst stored setup path` | Require one check. Optional group and corner selectors. Minimum slack among stored matches with native name tie order. Join the selected data section to its physical evidence, peak slew and load, cell and wire increments, largest step, distinct counts and bbox union. |
| `fanout_review` | `global_route highest fanout review` | Highest load-pin count on a SIGNAL net, then native name ascending. Join by object ID to drivers, distinct receiving instances, first and last three examples and bbox union. |
| `region_counts` | `place region counts [0,1,100,120] um` | `bbox_um` is [left,bottom,right,top] with positive width and height. Use decimal notation, up to 10 integral and 12 fractional digits per coordinate. Count macros and standard cells with positive bbox intersection area. No edge contact. |
| `inventory_history` | `input -> place -> global_route inventory history` | `to` and optional `via` in the same run and revision. Return counts in requested order and destination minus initial instance and net counts. |
| `measure` | `global_route net count and worst setup slack` | Read up to eight quantities or test a conjunction. Require `to` exactly for instance changes. See below. |
| `stage_review` | `place to global_route stage review` | Require `to`. Compare inventories and unique native instance names. At the destination include both worst stored checks, delay split, largest step, peaks, physical footprint and highest fanout receivers. |

For a conditional review use `place to global_route stage review: setup slack < 0 ns and max fanout >= 50` or `从布局到全局布线，建立裕量低于0纳秒且最高扇出至少50`. The typed call accepts `criteria="setup_slack_ns<0,max_fanout>=50"`. Supply 1–8 distinct comparisons, all joined by AND. Supported fields are `setup_slack_ns`, `hold_slack_ns`, `added_count`, `removed_count`, `master_changed_count`, `max_fanout` and `receiving_instance_count` on the selected net. Use <, <=, =, >= or > and up to 12 digits per part in decimal notation. Counts take unsigned integers. Include ns or 纳秒 for slack in questions. Threshold strings preserve the supplied precision. The service compares the decimal representation of each measured value without display rounding.

A conditional read still verifies the entire stage review. It returns observations, thresholds, individual matches and `all_match` only with complete evidence. A false result can be available. Missing evidence gives no aggregate decision. Sampled slack is not signoff WNS. None of these reads runs STA, establishes causality or authorizes design changes.

## Scoped measurements

For a narrow observation use `StageSession(client, stages, current="global_route", baseline="place")` and `ask(question)`. The host supplies defaults, never the insertion order. The equivalent CLI flags are `--current` and `--baseline` with `--stage`. The reference requires a distinct bound current stage. Explicit stages in the request still have meaning. Use the ordered pair with a full stage review when all review sections are required.

Programmatic callers can send `{"snapshot":"place","task":"measure","to":"global_route","measures":"added_count>3,setup_slack_ns<0"}` through the bound session. With a single snapshot omit `to` and omit change fields. Supply a comma-separated list of 1–8 distinct terms. Either read names only or compare all terms using `<`, `<=`, `=`, `>=` or `>`. Comparisons accept unsigned integer counts or signed decimal times in ns with up to 12 integer and 12 fractional digits. Text questions require explicit ns units for numeric timing thresholds. Zero-sign questions such as “is setup slack negative” are also supported.

| Quantities | Field names | Basis |
| --- | --- | --- |
| Counts | `instance_count`, `net_count`, `standard_cell_count`, `macro_count` | Indexed population checked against declared totals. Cell classes require native macro flags. |
| Changes | `common_count`, `added_count`, `removed_count`, `master_changed_count` | Exact instance-name matches from the source to the destination of one design, run and revision. |
| Fanout | `max_fanout`, `receiving_instance_count` | Load pins and distinct receiving instances of the highest fanout SIGNAL net. |
| Stored timing | `setup_` or `hold_` followed by `slack_ns`, `arrival_ns`, `required_ns`, `cell_increment_ns` or `wire_increment_ns` | One minimum-slack stored path per requested check. These values cannot establish full timing closure. |

Non-change quantities describe the destination when `to` is present. Results include `stage`, optional `from_stage`, and either `values` or `checks` plus `all_match`. Missing required evidence suppresses the answer. For unsupported questions the host may call `StageSession.prepare` separately. With an explicit current stage this proposes at most one bounded observation. It can also suggest a named object, a path or positive-area overlap counts for a given rectangle in micrometres. The outer status remains `needs_investigation` even when every suggested field is available. This is a heuristic subset. Never assume that it covers all clauses, explanations or requested units. The pure helper `prepare_measurements(question, stages, current=..., baseline=...)` performs no I/O.

## Instance power

A bound `StageSession.ask('global_route power of instance "top/u[2]"')` returns `needs_analysis`, `operation="instance-power"`, the bound stage and `options.name`. It accepts short English and Chinese forms. Omit the stage only with a bound `current`. For a typed host, `session.report(question, schema)` also recognizes a narrow native command such as `report_power -instances top/u[2] -format json -digits 9 at global_route`. Supply the schema of the answer object itself with exactly four numeric properties `internal_w`, `switching_w`, `leakage_w` and `total_w`. A plan is neither an answer nor authorization. The host must independently verify the selected snapshot and native object for the intended calculation. No analysis is dispatched through the stored facts tool.

`session.mentions(text, stage="global_route", kind="instance")` can help locate names before planning. Omit the stage with a bound current stage. Kinds are instance, net and pin. This performs one public read batch using up to 20 distinct names taken from at most 4096 characters of single-line text. English words can also be candidates. Use ASCII double quotes around names containing whitespace, a trailing period or unusual punctuation. Object spellings must match the snapshot exactly. Ambiguity or truncation suppresses the list. Malformed or mismatched responses can raise `EdaAiError`. Matches include the object ID and Python half-open character offsets `[start, end)` into the unmodified text. These are literal occurrences only. The status is always `needs_investigation`. Absence of a match does not prove absence from the design. The CLI uses `--stage`, `--current`, `--mentions` and optional `--kind`.

### Explicit submission and recovery

```python
# Persist a unique request_id before submitting. Never change it on retry.
ticket = client.submit_instance_power(snapshot_id, name=native_name, request_id=request_id)
# Persist ticket before waiting.
result = client.resume_instance_power(ticket, wait_seconds=60)
if result["status"] == "available":
    deliver(result["answer"])
```

- Use a writable Data Foundation with an execution service and original timing inputs. A stable request ID is 1–64 ASCII letters, digits, underscores or hyphens. Allocate one per calculation across the execution service. An optional native `scene` is part of the request. A name is an exact database instance name, up to 4096 UTF-8 bytes. The CLI generates a request ID and stores it before sending anything. It accepts an explicit `--request-id`. Use the same service URL, file and options for retries. Keep the file private to one task and one writer. Protect it like other analysis metadata.
- The first POST to `/snapshots/{id}/analyses/instance-power` with `request_id`, `name` and optional `scene` returns an available submission receipt only. `data.ticket` adds `snapshot_id`, `run_id` and `request_sha256`. If that reply is lost, repeat the identical POST with the same key. A different calculation under that key is rejected by the execution service. A fresh calculation requires a fresh key and file.
- GET the same route with the ticket fields other than `snapshot_id` plus optional integer `wait_seconds` in 0–120. Use this outside read batches. A saved run is only polled, never resubmitted. `--resume` also refuses to submit a pre-receipt file. CLI waiting defaults to 60 seconds and SDK polling to 0. Polling returns pending or failed without numbers for non-success runs. HTTP marks them partial. Transport, malformed data and evidence errors raise exceptions. The CLI exits with 0 on success, 2 on pending, 1 on runtime error or terminal failure. Standard argparse usage errors also exit 2 and have no JSON result.
- Success requires the original request binding, matching execution, one original native report, validated byte count and SHA-256, exact instance selection and finite values in W. The SDK returns `answer`, run, artifact ID and SHA-256. CLI `--answer-only` returns just the JSON object containing `answer` on success. Retrieve the full response via the ticket. Keep access to the original snapshot and execution artifacts. A change to the underlying task definition can invalidate an old binding. Recovery requires an online service.
- Without a request ID, `create_analysis` retains the legacy synchronous API. It waits up to 120 seconds on the server. SDK transport timeout is at least 135 seconds for this operation. An incomplete result retains `data.native_query` even under projection. Use the legacy result path to inspect that run. It has no new ticket and repeating the legacy POST may create another job.

## Exact path traces

Use SDK 0.2.3.dev10 with Data Foundation 0.2.2.dev10 and newly exported combined snapshots. `StageSession.trace(stages, *, startpoint, endpoint, check, fields=None, schema=None, sections=None, supplements=None)` reads one to three ordered, distinct stages of the same design, revision and run. Supply exact native names and one of `setup` or `hold`. The read-only question forms include `place -> global_route setup trace U/Q -> V/D` and `从布局到全局布线，追踪建立路径 U/Q 到 V/D`. Never attach execution flags to a question.

Use at most one projection. A comma-separated `fields` list keeps stage names for repeated rows. The inner answer `schema` supports the existing object, homogeneous array and primitive type subset. Unsupported shapes fail before submission. Projection errors never fill defaults. The receipt identifies the original fact response before projection, including its selected sections. Retain and verify that response separately for audit. `--answer-only` suppresses metadata only for an available answer.

| Section | Fields |
| --- | --- |
| timing (always) | stage, source, group, corner, ideal_clocks, parasitic_mode, slack_ns, arrival_ns, required_ns |
| pins | data_pin_names |
| peaks | max_slew_pin, max_slew_ns, max_capacitance_pin, max_capacitance_ff |
| footprint | instance_count, net_count, macro_count, bbox_um |
| increments | cell_increment_ns, wire_increment_ns, largest_increment_ns, from_pin, to_pin |

The SDK trace helper defaults to all sections. Direct `path_trace` facts default to timing. Use the first snapshot with optional `via` and `to` in order. Optional `timing`, `via_timing` and `to_timing` must be bound directed snapshots for their respective stages. A missing, ambiguous, incompatible or incomplete path prevents the whole comparison. Multi-stage `slack_change_ns` is last minus first. Check conditions before interpreting it. Endpoints do not imply an identical interior route. Peaks use reported data points only, in source order on ties. Increments use adjacent source arrivals, classifying the same nonempty instance as cell delay. Clocks are excluded from point and footprint calculations.

`StageSession.path_reader(...).tool()` offers only read access to fields of the already selected path. Its `call` returns `needs_investigation` and optional `evidence`. An empty field list abstains. Always verify intent independently. Model-selected fields alone cannot establish causes, recommendations, complete coverage or permission to execute.

**Read-only follow-ups (0.2.3.dev19).** With `chip-trace --run RUN` supply bare
`--stage NAME` in observation order. Each must resolve to one original flow
snapshot. Alternatively supply explicit `--stage NAME=ID` without a run.
`--path START END --check setup|hold --ask TEXT` recognizes a complete field
request before a read. This never authorizes execution. For a future review,
`--save FILE` writes the full underlying response to a new private file.
Keep the returned receipt separately. Neither saving nor using a field question
is supported for submissions or resume. Saving requires a visible receipt.

`StoredPath(packet, receipt=trusted_sha)` verifies a private copy once,
including identity, ordered stages, check, pins, group, corner and proof
references for an available observation. A digest is not authentication.
Use `.select(fields=...)`, `.select(schema=...)` or `.ask(text)`, optionally with
`at=stage`. Only an explicit stage selects a single row from a longer trace.
The CLI equivalent is `chip-trace --replay FILE --receipt SHA [--at STAGE]`
with optional `--fields`, `--schema` or `--ask`. Projected views refer to the
original `source_receipt`. They cannot create evidence, refresh, change scope
or fill gaps. Absent sections and unsupported questions stay
`needs_investigation`. Incomplete packets stay `partial`. CLI code 2 covers both.
`compile_path_question(text, count=n, at=stage)` is a pure field recognizer
for a preselected scope. It returns a comma-separated selection or None.

`reader.reports({label: request, ...})` accepts exactly one of `fields`,
`schema`, `question` per request plus optional `at`. Invalid bindings or
shapes fail before any read. Group requests for the same stage sequence,
reuse a verified wider observation where possible, and retry a narrower
explicit section set at most once per scope if a combined read is incomplete.
Never replace a missing stage. Check each item in `results`, keep `proofs`
by receipt even if the session evicts them, and investigate `pending`.
No execution or model fallback is implicit.

For an already imported directed result, use `chip-trace --collect JOB
--receipt FINAL_SHA [--save FILE]` on the original service. Bind the regular
private job file and a separately trusted receipt from a successful response
using the job's original sections. The initial receipt in the journal cannot
authorize a different result. `eda_ai_client.trace.collect_path` returns the
original packet via one verified GET. This checks observation identity, not
the scheduler's history. No polling, import, rewriting the job or re-execution.
Apply projections to the verified observation as for replay.

Only a host that already certifies the meaning of the output schema, report
text and check may call `StageSession.report(question, schema, path_check="setup",
stage_order=[...])`. Use an English exact path header such as
`For setup path "A/Q" -> "B/D", report slack per stage.`. Supply all ordered
bound stages for comparisons. For single-stage reports the header must agree
with any current stage. The host must confirm the producer's max/setup or
min/hold convention before accepting such labels. The header identifies
literal pins. Checks on the body reject common conflicts, but cannot validate
arbitrary conditions. Never route arbitrary text to this method. In
`chip-facts --report ... --answer-schema FILE --path-check setup`, pass
explicit stage bindings in observation order. No implicit directed queries.

`eda_ai_client.trace.analyze_path` requires explicit `mode="missing"` or `mode="fresh"`, a dedicated `pathlib.Path` journal and a mapping ordered by stage. Keep a single writer. A request is saved before each new submission and the execution ID is persisted before polling. Reuse the same request after transport failure. `resume_path(client, journal)` may poll and import only previously submitted runs. Missing execution IDs require the explicit original command. The journal binds service URL, ordered stages, check, endpoints, sections, mode and initial receipt. Protect it like other design metadata. CLI exit codes are 0 for available, 2 for partial or pending, 1 for failures or investigation. The wait budget applies per stage and excludes submission, transport and actual import work.

GET timing status uses the v0.2 envelope. Submission and import POSTs return plain receipts. A directed job checks both the parent and task before import. `pending` with `execution_status=succeeded` and `import_status=waiting_for_writer` means resume the same job when the importer is available. Never treat a timeout or success of a native process as a timing value.

## Connectivity reports

Since 0.2.3.dev11, `StageSession.from_run(client, run_id, stages, *, design_id=None, revision_id=None, current=None, baseline=None, capacity=32)` pins original flow snapshots by exact stage. Each resolution must have one matching candidate. It verifies the design, revision and run across stages and checks returned proof identities. Missing or ambiguous bindings raise an error. The order of lookup never sets a default stage. Resolve once per investigation.

Use `chip-facts --run RUN --ask QUESTION` for recognized questions naming input, floorplan, place, cts, global_route, detailed_route or finish. For other names or a host-selected current stage use repeated `--stage NAME` with `--run`. Without a run keep `--stage NAME=ID`. Schema inspection and offline replay require existing explicit bindings. For connectivity requests, `--fields` selects comma-separated keys and `--answer-schema FILE` takes the inner answer object schema instead. On success `--answer-only` emits the answer wrapper. On failure check the status or CLI error. Never interpret it as an empty answer.

`session.links(stages, kind=..., name=..., with_instance=None, limit=3, fields=None, schema=None)` uses one to three distinct bound stages in the order supplied. Quote names in natural questions to preserve bus escapes and spaces. Read only complete reports. An absent owner bbox is null. More than ten drivers, incomplete proof or unverified connectivity prevents delivery.

| Kind | Example question | Selected facts |
| --- | --- | --- |
| instance | `place instance links "U"` | Master, orientation, bbox_um, SIGNAL pin counts, pins and nets |
| macro | `place -> global_route macro links "M"` | Same facts for a verified macro |
| net | `place -> global_route net connections of "N"` | Load count, drivers, receiving owner counts by class, union bbox and macro examples |
| shared | `place shared links "A" and "B"` | Requires with_instance, returns bbox-center Manhattan distance and directly shared SIGNAL net count and examples |

The first snapshot is followed by optional via and to. The 1–10 limit applies to examples. Inputs use ascending native local pin names, outputs use distinct nets by decreasing load count then ascending name. Multi-stage `unchanged` covers exactly the four fields in `compared_fields` (box, orientation and two SIGNAL counts). Network load change is last minus first. No connectivity result establishes timing reachability or causation. The older `shared nets` question continues to require the full list.

`session.select_links(receipt, fields=...)` or `schema=...` revalidates a retained response without HTTP. For a saved report first use `session.replay(packet, receipt=trusted_receipt)` in a session with the original bindings. Multi-stage field lists include the stage label. Typed schemas can select rows by actual stage name, distinct SIGNAL net count as signal_net_count, macro count as receiving_macro_count, or first_three_macros, last_three_macros and first_three_shared_nets if limit permits. Unknown columns and incompatible nulls require investigation.

Use `session.report` only under the canonical English contract described above. A named instance, macro, net or pair can supply the object slots. Single-stage requests without an explicit stage need a host-bound current. Changes require an explicit ordered pair. Bind unspecified three-stage orders yourself with `links`. Never use a schema as authorization for a side effect or as a substitute for interpreting arbitrary user text.

## Stage reports

Use SDK 0.2.3.dev12 with Data Foundation 0.2.2.dev12. `StageSession.brief(stage, *, fields=None, schema=None)` reads one verified snapshot. Use comma-separated top-level fields or the typed inner answer schema. Without either, it requests all five sections. Available fields are the four counts `instance_count,standard_cell_count,macro_count,net_count`, `core_bbox_um,macro_area_um2,macro_area_percent`, `clocks` and worst stored `max` and `min` checks. The core percentage uses summed full macro bbox areas, counting overlaps per macro. Path types include asynchronous checks. They are distinct from setup/hold data-path filters. Clocks come from the loaded constraint table and use the declared unit. Neither a clock table nor a sorted region macro list may silently truncate beyond 256 entries.

`select_brief(receipt, fields=...)` or `select_brief(receipt, schema=...)` verifies a retained packet and reshapes its available sections locally. The receipt covers the original section packet. Unrequested sections are never fetched on replay. Unsupported contracts or unavailable fields need investigation. With the CLI, save the proof with `--save`, keep the trusted receipt separately and replay with `--stage NAME=SNAPSHOT_ID --replay FILE --receipt SHA256 --fields clocks`. Only use `--report` or `session.report` with a host-certified template and typed schema. Supply explicit stage bindings and `--current` when a template leaves the stage implicit. Ordinary questions use `--ask` or `session.ask`. Unsupported modifiers must remain unresolved.

`measure` now includes `min_period_ns,max_period_ns,physical_clock_count,virtual_clock_count,macro_area_percent,max_slack_ns,min_slack_ns`. Physical clocks here means non-virtual. Prefix any of these or any inventory count with `delta_` for the signed change, destination minus origin. For example, `session.inspect(dict(snapshot="place",to="global_route",task="measure",measures="delta_max_slack_ns>=0,delta_net_count<=0"))` checks two conditions in one run. Both operands are included. Sign, equality, percentages and ns are explicit. Rounding for display before checking can change the outcome.

`scan_runs(client, runs, question, *, stages=None, exceptions_only=False, on_proof=None)` compiles a stage-qualified question once. It supports numeric measurements, inventory history, stage reports and region counts or macro lists. Stages, when provided, must match the question exactly. A separate session resolves each distinct run ID. Each transition belongs to one run. Results remain in request order. A missing, ambiguous or unverifiable run contributes to `unavailable` and makes the output `partial`. Only comparisons allow `exceptions_only`, which omits successful matches while keeping failed checks and incomplete runs visible. A completed comparison can be false and still have status `available`. This is a read, without adoption or execution.

CLI scans repeat `--run` with `--ask` and optionally `--stage`, `--exceptions-only` or `--save`. A scan save is a map of run ID to full packet, including successful matches. The SDK invokes `on_proof(run_id, packet)` for each retrieved packet. Keep trusted receipts before filtering if a later audit needs every run. For offline replay, select the corresponding packet and bind the same snapshot IDs. No implicit cross-run ranking, cache, or substitution occurs.

### Binding a complete question to one run

Version 0.2.3.dev13 adds `StageSession.for_question(client, run_id, question, *, current=None, baseline=None)`. Supply the complete question, then pass it unchanged to `session.ask(question)`. The first call parses the request and resolves only its stages or the explicitly selected pair. It reads no fact payloads. The CLI uses this route for one `--run` with `--ask` when no explicit `--stage` was given. Recognized flow labels are input, floorplan, place, cts, global_route, detailed_route and finish. A host can supply its own selected stage names. A baseline requires a distinct current stage. The requested target must agree with the selection. For explicit lists or other requirements use `from_run`.

An unrecognized read or inconsistent selection raises `ValueError` before lookup. Missing or ambiguous flow identity raises `EdaAiError`. `session.pinned_scopes()` returns copies of the original snapshot, design, revision, run and stage identifiers in binding order. An alias-only session has no original flow identity and raises `ValueError`. A downstream reader should compare all five identifiers before using the evidence. The API does not grant analysis or write permissions.

Bilingual report requests may combine sections or list the fields of an entire section in any order. Each field must use its native unit, e.g. slack in ns, coordinates in µm and area in µm². “Minimum-slack path from the stored max checks” selects the least slack among max checks. Thresholds and stage changes retain their comparison direction. A yes/no label requires a complete predicate. Unknown modifiers, duplicated sections and conflicting stages cannot be discarded to complete a read. This vocabulary is bounded. If it does not cover a request, preserve the question for clarification or investigation. The wire contract remains 0.2.

### Single-result timing questions

SDK 0.2.3.dev14 recognizes a single check before or after its metric in
`compile_question` and `FactSession.ask`. For example, `hold 的最差裕量` requests
the signed HOLD_WS and `TNS on the hold side` requests HOLD_TNS. Explicit
WNS remains clipped at zero. A check spanning a list such as `hold WS and TNS`
is ambiguous. Supply each fully qualified name. Queries with extra conditions,
control characters or unresolved stages do not qualify for this direct read.
Common conversational openings can refer to the one supplied result.
No freshness lookup, new analysis or comparison is implied.

### Routing grid questions

SDK 0.2.3.dev16 uses the Data Foundation 0.2.2.dev13 facts extension.
Bind a flow run and an explicit stage. The same read is available to typed hosts.

```python
s = StageSession.from_run(client, run_id, ["global_route"])
r = s.ask("global_route M2-M5 routing hotspots top 3")
# Equivalently, supply the expanded layers to the structured operation.
r = s.inspect(dict(snapshot="global_route", task="hotspots",
                   layers="M2,M3,M4,M5", limit=3))
```

`grid_rank` returns `cell_count`, `overflow_cell_count`, `total_overflow` and
`cells`. Select 1–10 cells (default 1) across the union of named layers.
Order by descending overflow, descending utilization (zero at zero capacity),
then natural layer, x and y indices ascending. Each cell has a source line,
indices, capacity, usage, overflow, utilization and DBU and micrometre boxes.
`hotspots` adds `overlap` with standard cell and macro counts and sorted macro
names from the same snapshot. A zero-overflow winner is possible. Never
infer causality from geometric overlap. Missing evidence blocks the ranking.

The question parser expands an inclusive range of at most 128 numbered layers
with one prefix. Commas list distinct exact names. Preserve spelling and case.
Single-cell `grid_rank` supports a flat typed projection. A host using `report`
must specify original global-routing data, the full supported tie policy and
the six fields `layer,x_index,y_index,capacity,usage,overflow`. A shape alone
cannot select the calculation. The saved proof retains the complete read.

`--text` renders a single online read or verified saved packet in Chinese.
Keep the receipt separately. Replay checks identity, selectors, region boxes,
source categories, totals, order and units against the packet. It cannot
authenticate the producer or rescan the original grid. Use the original
typed projection online when a particular output schema is required.
For unsupported wording, `prepare_evidence` can suggest one scoped read to
investigate. A suggestion is never an answer or a reason to drop a clause.

### Final PPA screening

SDK 0.2.3.dev15 adds a client operation over the existing 0.2 comparison
contract. No server change is required. Supply result objects with one design,
objective and condition, distinct runs and distinct ORFS snapshots.

```python
from eda_ai_client import compile_screen, screen_results, screen_text

plan = compile_screen("minimum power where WS>=base,HOLD_WS>=base")
if plan is not None:
    archive = {}
    report = screen_results(client, reference, candidates, **plan,
                            on_proof=archive.__setitem__)
    print(screen_text(report))
```

- A plan contains exactly one of `minimum` and `maximum`, and `where`. An
  unsupported complete question returns `None`. Preserve it for clarification
  or investigation. The SDK never calls a model to guess a narrower question.
- The six final measurements are WS and HOLD_WS (signed), TNS and HOLD_TNS
  in ns, POWER_TOTAL in W and AREA in um^2. A predicate compares a field with
  `base` or a signed decimal using `< <= = >= >`. Prefix `delta_` compares
  candidate minus reference against a decimal only. Separate conjunctions
  by commas. There is no tolerance or automatic unit conversion. Thresholds
  use decimal arithmetic on the JSON numbers as parsed by the SDK.
- Every candidate needs a verified baseline-to-candidate comparison. The SDK
  checks final scope, corner, conditions, source references, keys, values,
  units and deltas. The reference is excluded. An optional `eligible` set
  restricts ranking to particular candidate run IDs. It never suppresses a
  read. The caller owns business eligibility, validation and adoption.
- An available result returns all ties in input order. Each carries its
  comparison receipt and all six values and changes. No eligible match gives
  an empty tie list and a null value. `failed_checks` counts failed predicates
  independently. Partial evidence gives `answer=None`. Invalid input or a
  conflicting measurement fails the request.
- Pass a trusted, complete run-to-packet map in `proofs` to recompute offline.
  The caller authenticates the archive separately. The SDK verifies packet
  hashes, query direction, coverage and measured bindings on every replay.
  Compare receipts do not authenticate the archive or attest to local file
  contents. CLI `--save` creates a new comparison archive. The top-level
  `receipt` hashes that file. Supply it with `--saved-comparisons` and the
  same measured inputs. Incomplete archives cannot reconstruct missing reads.
  CLI exit codes are 0 for a complete answer including an empty set, 2 for
  partial evidence and 1 for rejected data. Argument parsing errors exit 2.

### Power and timing tradeoffs

In 0.2.3.dev18 use `screen_results(client, reference, candidates, tradeoffs=True,
loss_ps="0,0.167,2", eligible=run_ids)` or `chip-facts --result BASE --candidate A
--candidate B --tradeoffs --loss-ps 0,0.167,2`. Omit the optional limits to
see the breakpoints and all candidate deltas in the text view. The JSON
always retains the details of a complete comparison. The SDK does not infer
business eligibility. Apply the same `eligible` and `where` on each call.
All evidence requirements in final PPA screening still apply.

- The baseline is excluded. After filtering, maximize both signed worst
  slacks and both TNS values, minimize instance area and total power. Each
  row identifies improvements and regressions against the baseline.
  A `dominated_by` witness is at least as good in all six and better in one
  or more. Every row without a witness is in `frontier`, including ties.
  `rejected` records failed checks. Missing evidence blocks the group answer.
- `power_steps` includes each smallest common slack loss limit where the
  set of minimum-power runs changes. Each slack is constrained separately.
  Require strictly lower power and no increase in area or reduction in either
  TNS relative to the baseline. Consider all eligible rows, including runs
  tied on power that are dominated on other dimensions. `choices` answers
  optional limits in order with repeats. Pass comma-separated nonnegative
  decimals in ps. Arithmetic uses the decimal spelling of parsed measurements.
  `loss_ps` and `saving_uw` are decimal strings. `power_w` is a JSON number.
  No qualifying run yields an empty run list and null power and savings.
- Only after binding the above policy, use `compile_power_budgets(question)`
  for a complete request for limits. It returns a comma-separated string
  or `None`. Preserve any unsupported question in full.
  `prepare_power_budgets(question)` may identify a literal list in an
  unresolved question. Its `needs_investigation` result contains `question`,
  `quoted` and `proposed_loss_ps`. This does not establish intent.
  Never execute a proposal automatically. A strict inequality, a different
  rule for each slack or a request for adoption requires separate handling.
