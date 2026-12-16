# Agentic EDA Query Agent

This project provides read-only evidence queries and durable, bounded timing
investigations for ASIC physical design. Design facts come through the Data
Interface SDK/HTTP; Toolkits owns OpenROAD commands and EF owns task execution.

## Stored questions

```bash
python -m query_agent investigate 'WNS是多少？' --snapshot "$METRICS_ID" \
  --state-root "$STATE_DIR" --data-url "$DATA_URL" --output answer
```

The investigate CLI attempts one complete stored question before invoking a model.
The host binds one subject or two runs, baseline first. A unique snapshot is
required for each requested domain. For `candidate review`, supply all three
domains of each run. Full evidence and budgets remain in the normal checkpoint.
`--output answer` emits the verified data, investigation ID, evidence ID and
receipt on success. An active investigation can have a null answer. Retrieve
details with `state` and the same state root. The default state output stays
compatible. `--manual`, context output, explicit semantic judgments and budgets
below two steps bypass automatic delivery. Failed and partial reads retain their
evidence for investigation.

For broader [professional questions](docs/investigation.md#prepared-result-evidence),
`investigate --prepare-review --background FILE` can collect measured results
before the first model turn. An active response carries evidence only. Use
`context ID --opening` to see the full question, skills and a decision example.
An answer can cite the prepared metrics by ID without transcribing numbers.

For an ordered stage comparison, bind one subject snapshot per stage of the same
run. For example, use `investigate 'place → global_route turnover' --snapshot "$P" --snapshot "$G" --output answer`
with the usual state root and data URL. Stage order comes from the question.
`global_route setup 路径复核 A/Q → B/D` joins stored timing and physical facts.
`place → global_route hold 路径变化 A/Q → B/D` tracks the same endpoints.
A third stage can be named in the middle. A missing sample, truncated shared
net list, ambiguous binding or request for new STA keeps the investigation open.
The read planner never submits a native job.

For longer requests, `--prepare-evidence` can additionally make one scoped,
budgeted initial read. An inferred starting point can never produce an automatic
answer. Inspect the returned identifiers and complete the remaining work. This
option requires at least two allowed tool calls. It never launches native tools.
Application integrators opt in by injecting the StoredQuestions adapter.

For stored engineering facts, an investigation on a capable Data Foundation
can use one scoped read with path `/snapshots/{id}/facts` and separate string
arguments such as `task=critical`, `check=both`, `limit=1`. The read verifies a
full receipt through the installed SDK and checkpoints the proof. Its model
view keeps the answer, coverage gaps and receipt. Retrieve `/data/proof` with
an evidence page for source details. Cross-snapshot selectors are checked
against fixed scopes. Send comparisons from baseline to candidate.

Recognized fact questions use a short initial catalog. Diagnostics, non-fact
reads and incomplete evidence restore the investigation catalog and enabled
skills. The text heuristic changes context only. It cannot authorize tools.
For an authorized STA action, `reuse_imported=true` lets the agent substitute
a scoped critical-path read from a matching completed import in this investigation.
Parent, endpoints, group, checks, both sample counts and expected artifacts must
match. The read supports up to ten paths per check. Otherwise normal submission
and budgets apply. Default false requests a fresh execution. Imported reports
remain samples. No cross-investigation cache is consulted.

The simple `ask` path retains deterministic planning and sufficiency checks.
The new `investigate` path supports competing hypotheses, original source
retrieval, explicit supplementary STA, pause/resume, and evidence-backed handoff.
Codex hosted/adapter modes and official DeepSeek Flash share one application.
Optional JEV judgments remain advice. See [investigation usage](docs/investigation.md).

Engineering checks and real execution receipts are separate from diagnosis
quality measurements. Development failures and the frozen formal comparison
must be reviewed before claiming reliable causal reasoning or lower cost.

## Development

```bash
python -m pip install -e '.[dev]'
ruff check .
ruff format --check .
pyright
lint-imports
pytest
```

Execution uses the published client wheel and HTTP; no kernel implementation
or sibling source checkout is imported.

## 独立开发工作区（2026-10-08）

这是主 Query Agent 实现，保留原独立仓库的未提交工作。原平台 apps/query_agent
是不同的历史服务实现；没有并入本项目。
使用上级 `python3 dev.py query-agent check` 或 `python3 dev.py query-agent shell`。
执行生命周期走 HTTP 适配器；设计数据走已安装的 Data Interface 0.2 wheel。
接口歧义、缺数据与错误归属分别返回 NEEDS_MORE_DATA 或 FAILED，不能伪造成功。

## 0.2 actual integration

```bash
query-agent ask "timing WNS" --data-url http://127.0.0.1:18924 --run RUN --stage timing
query-agent ask "Compare WNS difference" --kernel-url http://127.0.0.1:18700 \
  --data-url http://127.0.0.1:18924 --design DESIGN --stage timing --compare-runs BASE CHANGED
```

Unique snapshot/revision/run/stage identity stays in typed evidence. Successful
execution control stages and indexed data stages have different meanings.
Metric answers require units, corner and registered source digest; a metric
change alone cannot prove resizing caused it. The `ask` planner and sufficiency policy remain deterministic. Supplementary
analysis is available only in the explicit investigation workflow described above.

Codex can parse reports and compare values directly. This project supplies a
reusable evidence and answerability policy; the paired pilot does not establish
better reasoning or lower latency. See ../admin/ACCEPTANCE_REPORT.md and
CONTRIBUTING.md for gates and known gaps.

## Stage inspections

In an investigation with explicitly fixed subject snapshots, the planner recognizes `place to global_route stage review` and `从布局到全局布线，建立裕量 < 0 ns 且 最高扇出 ≥ 50`. Each stage must belong to one design, revision and run. Both require physical facts and the destination additionally needs timing facts. The planner issues one read with the original scope ordering. The result covers stored timing samples, inventory changes and the highest fanout SIGNAL net. Conditions classify the observations only. Missing evidence cannot become a negative decision. Unknown requests continue through investigation.

For smaller tasks use `global_route review the worst stored hold path`, `global_route highest fanout review`, `place region counts [0,0,100,100] um` or `place to global_route inventory history`. These requests do not submit a new execution.

## Measurements with a selected stage

```bash
query-agent investigate '新增实例数和标准单元数分别是多少？' \
  --state-root "$STATE" --data-url "$DATA_URL" --output answer \
  --snapshot "$PLACE_ID" --snapshot "$ROUTE_ID" --current global_route --baseline place
```

Give the current stage for a single snapshot. For a same-run transition also name a baseline. The names must exactly cover the selected snapshots of a single revision. Argument order does not determine direction. The ordinary multi-run workflow remains separate. The default host can answer a recognized request with one stored read, an evidence ID and a receipt. Comparisons such as “最高扇出至少50且建立裕量低于0纳秒吗？” use stored samples and the highest fanout SIGNAL net. Incomplete evidence cannot close an investigation.

For complex text, add `--prepare-evidence` to try one initial observation. An active response with `answer: null` may carry `evidence_only.observations` and a receipt. Use these values to start reasoning. Recheck every requested field, scope and unit. Initial evidence never supplies a verdict. The host still owns fallback and any execution authorization.

## Stored exact paths

With SDK 0.2.3.dev10 and Data Foundation 0.2.2.dev10, a fixed investigation
can ask `place -> global_route setup trace U/Q -> V/D` or
`从布局到全局布线，追踪建立路径 U/Q 到 V/D`. Bind distinct stage snapshots of
one design, revision and run. Each stage must expose both timing and physical
facts. The planner checks both domains and the data adapter restricts
supplements to fixed scopes. No query starts a timing run. Treat absent
samples as missing evidence and keep unresolved questions open.
