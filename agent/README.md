# Agent dispatch

Consult this guide when operating ChipEvolve as the Control Agent. Start by
diagnosing the current registered result (`chip-evolve.py --config CONFIG
diagnose --result RESULT`) to gather cited facts, distinguish observations from
hypotheses, and choose the specialist whose actual edit surface and native
strategy match the bottleneck. Pass an explicit source result, objective,
context, and budget. Prefer the most targeted mechanism that the evidence
supports, and switch strategies dynamically with `--strategy KEY=VALUE` instead
of editing deployment configuration for one-off runs.

| Agent and entry | Choose it when | Actual edit surface and limits | Check the return |
| --- | --- | --- | --- |
| [Query Agent](query-agent/docs/investigation.md), `diagnose` | A baseline, regression, or candidate comparison needs cited evidence on timing, power, area, congestion, or failure root cause. | Read-only Data Interface SDK queries plus bounded supplemental OpenSTA analyses (`--analyses`). Never edits RTL, recipes, or binaries. | Verify design, run, snapshot bindings, citations, confirmed facts vs hypotheses, and remaining evidence gaps. |
| [Flow Agent](flow-agent/RUNNING.md), `run --capability flow` | Evidence points to ORFS flow parameters, floorplan/utilization/padding, CTS clustering, routing layer adjustments, or target clock recipe tuning. | 3-stage 14-D ORFS recipe knobs (Place 10-D, CTS 2-D, Route 2-D) with staged DRP resampling (`gwtw`/`elitist`) and optional Agentic/Predictor guidance. Never edits RTL or OpenROAD C++. | Compare routed candidates against the frozen reference; inspect stage records, rejections, and if a campaign timed out, recover verifiable candidates with `collect-flow --allow-failed-evidence`. |
| [DPLEvolve](dplevolve/AGENTS.md), `run --capability dpl` | Pre-CTS detailed placement, legalization, displacement, or placement-induced HPWL/congestion is the bottleneck. | OpenROAD C++ detailed-placement extension `tools/OpenROAD/src/dpl_evolve/` (`detailed_placement_evolve`, `improve_placement_evolve`, `optimize_mirroring_evolve`, legalizer-to-DPO handoff). Never edits RTL, ORFS Tcl recipes, or `rsz`/`rmp`. | Verify legal placement, HPWL/displacement, and downstream CTS + routing final metrics under the frozen objective. |
| [GoalEvolve](goalevolve/README.md#chipevolve-local-integration), `run --capability goal` | Timing, dynamic/leakage power, or area bottlenecks require evolving OpenROAD's optimization algorithms rather than recipe tuning alone. | Bounded OpenROAD C++ optimization subsystems `src/rsz` and `src/rmp` (gate sizing, buffering, VT selection, power recovery, logic restructuring) with official 4/4 validity checks. Never edits RTL or `dpl_evolve`. | Check native 4/4 validity, identify the exact source commit and OpenROAD binary, and compare routed final metrics against the objective. |
| [TimingECOAgent](timing-eco-agent/PLATFORM.md), `run --capability eco` | Post-route evidence shows localized setup violations (bad slew, high-fanout shared prefixes, long-wire RC stages) fixable without re-running full P&R. | 5 local post-route Tcl ECO primitives: `eco_resize_gate` (incl. VT swap), `eco_insert_buffer`, `eco_remove_buffer`, `eco_clone_gate`, `eco_clone_gate_worst_half`. Never touches flops, latches, clock cells, macros, IOs, or `dont_touch`/`dont_size` cells. | Inspect original vs returned setup/hold WNS/TNS across target path groups, electrical checks, displacement, and full-route validation. A no-op keeping the input is a valid outcome. |

For a source run that already satisfies the objective, keep the reference
unless evidence supports a specific further improvement. Use `compare` or
`candidates` for fast metric comparisons without launching a new model
investigation; run `diagnose` whenever you need causal path/stage evidence or
supplemental OpenSTA reports. If required inputs, proofs, or deployment
bindings are missing, report the exact missing item instead of guessing. When a
job fails or is still running, use `status` or `watch` to inspect its Execution
Foundation run and artifacts. `orfs` is the baseline and physical execution
capability.

## CLI commands

Run `python3 chip-evolve.py --config CONFIG COMMAND`. Each command accepts
`--help`.

| Command | Options | Purpose |
| --- | --- | --- |
| `diagnose` | `--result`, `--against`, `--question`, `--seconds`, `--steps`, `--analyses` | Investigate a registered result and optionally compare it with a reference. Export confirmed facts with resolvable citations for specialist dispatch. |
| `run` | `--design`, `--capability`, `--key`, `--source`, `--objective`, `--context`, `--code-source`, `--seconds`, `--rounds`, `--candidates`, `--flow-recipe`, `--environment`, `--operation`, `--strategy` | Run an ORFS baseline or dispatch a native specialist with optional per-run `--strategy KEY=VALUE` overrides. |
| `compare` | `--result`, `--against` | Compare measured results under matching conditions. |
| `candidates` | `--reference`, `--result` (repeatable), `--key` | Build a cited brief from candidate results and their reference. |
| `collect-flow` | `--design`, `--key`, `--allow-failed-evidence` | Recover completed Flow candidates. The flag also admits terminal failed or timed-out campaigns with verifiable evidence. Their collection is written to `completed-evidence/result.json` with the original execution state. |
| `validate` | `--result`, `--against`, `--key` | Independently verify a saved result against the reference. |
| `select` | `--result`, `--reason`, `--validation` | Record adoption using a passing validation receipt for the selected result. |
| `resume` | `--design`, `--key` | Recover an existing experiment's execution or delivery from saved state. |
| `continue-goal` | `--result`, `--context`, `--key`, `--seconds`, `--repository-graph` | Run one round from a qualified Goal source parent with completed power targets. The diagnosis snapshot must belong to the source result. The default budget is 21,600 seconds. |
| `status` | `--design` | Inspect experiments, active jobs, and recorded native progress. |
| `watch` | `--design`, `--run-id` | Observe an Execution Foundation run for the design. |
| `show` | `--result` | Display a saved result. |
| `leaf` | `--request` | Internal execution worker entry point with a prepared request. |

`diagnose` defaults to 600 seconds, 12 steps, and up to 2 new analysis jobs.
Query runs supplemental analyses through Execution Foundation and imports the
facts before citing them. Set `--analyses 0` to use existing facts only, or
increase `--steps`/`--seconds`/`--analyses` for complex multi-stage regressions.
The deployment's `query` section can override `model` (default `codex`),
`codex_mode` (default `hosted`), `max_tool_calls` (128), and `max_read_bytes`
(1,048,576).

## Specialist dispatch

Supply `--source` with a registered result. The specialist uses its objective
by default. An explicit `--objective` must match the source `objective_id`,
design, and measurement conditions. With `--context`, the launcher checks the
diagnosis against the source design, run, and snapshot. When `--context` is
omitted, it reuses the source's saved context if present or runs `diagnose`
automatically with the default Query budget. The default Query model and the
native DPL, Goal, and Timing ECO searches use a signed-in Codex CLI on `PATH`.

| Capability | Operations | Default seconds | Default rounds | Default candidates |
| --- | --- | ---: | ---: | ---: |
| `orfs` | `evolve` (baseline), `replay` (requires `--source`) | 5,400 | 1 | |
| `flow` | `evolve` | 10,800 | 2 | 12 |
| `dpl` | `evolve`, `replay`, `framework` | 10,800 | 1 | 4 |
| `goal` | `evolve`, `replay` | 10,800 | 1 | 4 |
| `eco` | `evolve` | 5,400 | 8 | |

`--operation` defaults to `evolve`. DPL `framework` runs its native baseline
methods (Diamond / negotiation / framework) for controlled comparison.
`--code-source` selects an existing measured DPL or Goal code result for
`--operation replay`. `--environment` selects a qualified environment receipt,
with the deployment's design-specific receipt used by default when configured.
Flow defaults to `--flow-recipe source`, which reconstructs the registered ORFS
recipe. `--flow-recipe legacy` uses the deployment's Flow tree. `--candidates`
sets the Flow batch width or the DPL and Goal Student count. Goal uses the
first requested Students in the campaign template and checks that the template
has enough slots.

### Per-run strategy overrides (`--strategy KEY=VALUE`)

Repeat `--strategy KEY=VALUE` on `run` to override deployment defaults for a
single experiment without editing the deployment JSON. Overrides are validated
before submission, persisted into `request.json`, and rejected on `orfs` or
unknown keys.

| Capability | Allowed `--strategy` keys & values | Deployment-only controls (`professional.<cap>`) |
| --- | --- | --- |
| `flow` | `objective` (`TNS_EVAL` \| `ecp` \| `wl` \| `combo`), `selection` (`gwtw` \| `elitist`), `agentic` (bool), `predictor` (bool; requires `TNS_EVAL`, auto-disables on other objectives unless explicitly forced), `no_llm` (bool; `-N`, requires `agentic=true`), `fresh` (bool; `-F`), `num_kill` (int ≥ 0; `-k`), `weight_wl` / `weight_ecp` (float ≥ 0; requires `objective=combo`), `max_concurrent_runs` (int ≥ 1), `seed` (int ≥ 0) | `extra_args` (list of native CLI strings), `execution` (`threads`, `memory_gib`, `stage_timeout_seconds`, `stage_memory_gib`, `clean_identity_quota`) |
| `dpl` | `start_kind` (`framework` \| `diamond` \| `default_negotiation`), `max_parallel` (int ≥ 1), `runtime_multiplier` (float > 0) | `physical_timeout_seconds` (3,600), `build_timeout_seconds` (5,400), `model`, `teacher_model`, `student_model`, `reasoning_effort` |
| `goal` | `promotion_policy` (`strict_evidence` \| `power_first`), `repository_graph` (`on` \| `off`) | `target_metrics`, `physical_memory_gib` |
| `eco` | `path_group` (e.g. `all`, `reg2reg`, `reg2out`), `drt_every_iter` (bool) | `session_memory_gib`, `pdk_template` |

### Native capabilities, strategies, and anti-patterns

Use the playbook below to match diagnosed symptoms to the right specialist and
strategy instead of relying on blind defaults.

#### 1. Flow Agent (A2-ORFO, `--capability flow`)

- **What it optimizes**: 14-D staged ORFS recipe search — **Place (10-D)**:
  `SYNTH_FLATTEN`, `CORE_UTILIZATION`, `CELL_PAD_IN_SITES_GLOBAL_PLACEMENT`,
  `CELL_PAD_IN_SITES_DETAIL_PLACEMENT`, `ENABLE_DPO`, `PLACE_DENSITY_LB_ADDON`,
  `TNS_END_PERCENT`, `FLOORPLAN_PIN_LAYER_ADJUST`,
  `FLOORPLAN_ABOVE_LAYER_ADJUST`, `clk_period`; **CTS (2-D)**:
  `CTS_CLUSTER_SIZE`, `CTS_CLUSTER_DIAMETER`; **Route (2-D)**:
  `PIN_LAYER_ADJUST`, `ABOVE_LAYER_ADJUST`.
- **Choosing `objective` (`-o`)**:
  - `TNS_EVAL` *(default)*: minimizes terminal `|TNS|` at fixed `CP_0` while
    enforcing the baseline power budget (`power_budget` in `drp_config.json`).
    The only objective supported by `-P` (`predictor=true`). Best when timing
    closure under a power ceiling is the primary goal.
  - `ecp`: minimizes effective clock period (`clk_period - WNS`). Use when
    pushing maximum frequency / tightening achievable clock period.
  - `wl`: minimizes wirelength. Use when diagnosis shows global routing
    congestion, long detours, or wire-dominated failure where reducing wire
    length unlocks routability.
  - `combo`: weighted combination of wirelength and ECP (`--strategy
    objective=combo --strategy weight_wl=0.4 --strategy weight_ecp=0.6`). Use
    when both routing congestion and clock period need joint pressure.
- **Choosing `selection` (`-s`)**:
  - `gwtw` *(default)*: Go-With-The-Winners Boltzmann resampling with
    `clean_identity_quota` lineage preservation. Best for multi-iteration
    exploration (`--rounds >= 2`, `--candidates >= 8`) to avoid premature
    convergence.
  - `elitist`: deterministically kills the worst `num_kill` (`-k`) runs at each
    stage barrier and clones the top donor. Best for tighter budgets or fast
    greedy convergence.
- **Choosing search guidance (`agentic`, `predictor`, `no_llm`)**:
  - `agentic=true` (`-A`, default): inter-iteration `optimize_agentic.py`
    (ReAct + TextGrad Critic + GPR/LHS hybrid candidate pool) and
    intra-iteration Agent1+Agent2 stage proposals. Multi-iteration `-A`
    requires `--candidates >= 3`.
  - `agentic=true` + `no_llm=true` (`-A -N`): keeps the numerical Agentic/BO
    machinery while disabling external LLM calls (useful for fast numerical
    baselines or LLM-free sweeps).
  - `agentic=false`: falls back to pure numerical `optimize.py`.
  - `predictor=true` (`-P`, default for `TNS_EVAL`): uses the neural
    QoR-comparator to rank/prune doomed runs at intermediate stages instead of
    waiting for finish. Automatically turns off when you switch `--strategy
    objective` away from `TNS_EVAL` unless you explicitly pass `predictor=true`
    (which is rejected upfront).
- **Do NOT dispatch Flow when**: the recipe is already well-tuned and the
  remaining failure is a handful of localized post-route paths (use `eco`), or
  an OpenROAD algorithm limitation in legalization (`dpl`) or sizing/power
  recovery (`goal`).

#### 2. DPLEvolve (`--capability dpl`)

- **What it optimizes**: C++ detailed-placement algorithms inside
  `tools/OpenROAD/src/dpl_evolve/` (`detailed_placement_evolve`,
  `improve_placement_evolve`, `optimize_mirroring_evolve`, legalizer→DPO
  handoff). Drives legal final HPWL, avg/max cell displacement, and pre-CTS
  placement quality.
- **Choosing `operation` & `start_kind`**:
  - `--operation framework`: runs native baseline legalizers (Diamond,
    negotiation, framework) with no LLM search to verify whether detailed
    placement itself moves the design before investing evolution budget.
  - `--operation evolve`: Teacher/Student C++ evolution (default 4 Students).
  - `--strategy start_kind=framework` *(default)*: starts from the constrained
    framework with LEGALM frontier support and bounded DPO handoff.
  - `--strategy start_kind=diamond`: starts from the clean Diamond base
    implementation when you want minimal prior structure.
  - `--strategy start_kind=default_negotiation`: starts from the
    negotiation-enabled layout when high-density overlap/conflict resolution is
    the bottleneck.
  - Tune `--strategy max_parallel=N` and `--strategy runtime_multiplier=M` to
    match host concurrency and design size.
- **Do NOT dispatch DPL when**: violations are driven by synthesis/floorplan
  knobs (`flow`), global power/VT/buffering policy (`goal`), or localized
  post-route setup fixes (`eco`).

#### 3. GoalEvolve (`--capability goal`)

- **What it optimizes**: bounded OpenROAD C++ optimization passes inside
  `src/rsz` and `src/rmp` (sizing, buffering, VT swapping, power recovery,
  logic restructuring), validated by full post-placement + global-route +
  official 4/4 checks.
- **Choosing `promotion_policy` & `repository_graph`**:
  - `--strategy promotion_policy=strict_evidence` *(default)*: promotes a
    candidate only on strict verified multi-metric goal attainment.
  - `--strategy promotion_policy=power_first`: prioritizes reaching dynamic and
    leakage power targets while keeping TNS within the configured ceiling, then
    pair with `continue-goal` to recover timing from that power-compliant
    parent.
  - `--strategy repository_graph=on` *(default)*: enables AST symbol-graph
    retrieval for Teacher/Student planning (`off` runs card-only ablation).
- **Do NOT dispatch Goal when**: simple ORFS parameter tuning (`flow`) or a
  local post-route ECO (`eco`) can resolve the issue at a fraction of the build
  and search cost.

#### 4. TimingECOAgent (`--capability eco`)

- **What it optimizes**: post-route localized setup violations using 5 Tcl ECO
  primitives (`eco_resize_gate` incl. VT swap, `eco_insert_buffer`,
  `eco_remove_buffer`, `eco_clone_gate`, `eco_clone_gate_worst_half`) and
  read-only net/path probes (`eco_top_paths_through`, `eco_net_sink_report`,
  `eco_rank_fanout_by_slack`). Never edits flops, latches, clock cells, macros,
  IOs, or `dont_touch`/`dont_size` instances.
- **Choosing `path_group` & `drt_every_iter`**:
  - `--strategy path_group=all` *(platform default)*: exposes violations across
    all path groups (`reg2reg`, `reg2out`, `in2reg`, etc.). Narrow to
    `reg2reg` or `reg2out` only when diagnosis confirms a specific target group.
  - `--strategy drt_every_iter=true` *(default)*: runs incremental detailed
    route calibration each round (most accurate on small/medium designs); set
    `drt_every_iter=false` on large designs where per-round DRT dominates
    runtime.
- **Do NOT dispatch ECO when**: the design has severe global routing
  congestion, large clock-period deficits across hundreds of unrelated cones,
  or global power/area targets (ECO is surgical setup closure, not global P&R
  redesign).

### Decision matrix (symptom -> dispatch)

| Diagnosed symptom | First choice & recommended strategy | Follow-up / escalation |
| --- | --- | --- |
| Post-route localized setup violations (small/moderate WNS, slew/fanout/long-wire bottlenecks, clean routing) | `eco` with `--rounds 8 --strategy path_group=all` | If ECO saturates or violations are widespread, escalate to `flow` or `goal`. |
| Unexplored ORFS recipe or timing closure under a power cap | `flow` with `--strategy objective=TNS_EVAL --strategy selection=gwtw` (`-A -P` on) | Use `--strategy selection=elitist --strategy num_kill=2` for tighter budgets, or `collect-flow --allow-failed-evidence` if timed out. |
| High routing congestion, detours, or wirelength-dominated delay | `flow` with `--strategy objective=wl` (or `objective=combo --strategy weight_wl=0.6 --strategy weight_ecp=0.4`) | If pre-CTS legalization/HPWL is the root cause, run `dpl --operation framework` then `dpl --operation evolve`. |
| Maximum-frequency push (reduce achievable clock period) | `flow` with `--strategy objective=ecp --strategy selection=gwtw` | Follow up with `eco` for residual localized setup paths. |
| High displacement / poor legalization / HPWL gap after placement | `dpl` with `--operation evolve --strategy start_kind=framework` (or `default_negotiation` under dense conflicts) | Replay winning code on new checkpoints with `--operation replay --code-source`. |
| Joint dynamic/leakage power + timing targets beyond ORFS recipe tuning | `goal` with `--strategy promotion_policy=power_first` (or `strict_evidence`), `--strategy repository_graph=on` | Once power targets are met, run `continue-goal` for timing recovery, then `eco` for final cleanup. |

Each module maintains its own runtime instructions and controller. Its
`AGENTS.md` guides work on its source code.

| Agent | Runtime instructions | Controller |
| --- | --- | --- |
| Query | [Investigation skills](query-agent/src/query_agent/skills) and [prompts](query-agent/src/query_agent/prompts) | [Investigation workflow](query-agent/docs/investigation.md) |
| Flow | [Prompts](flow-agent/flow/prompts.py) and [model settings](flow-agent/flow/drp_config.json) | [Native driver](flow-agent/flow/maindriver.sh) |
| DPL | [Teacher and Student templates](dplevolve/prompt_templates/teacher_loop) | [Platform workflow](dplevolve/scripts/platform) |
| Goal | [Teacher](goalevolve/goalevolve/agents/teacher.py) and [Student](goalevolve/goalevolve/agents/codex_student.py) | [Native CLI](goalevolve/goalevolve/cli.py) |
| ECO | [Expert instructions](timing-eco-agent/prompts/AGENTS.md) | [Native controller](timing-eco-agent/src/main_orch.py) |
