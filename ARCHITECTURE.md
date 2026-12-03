# ChipEvolve Architecture

Codex is the **Control Agent**: it interprets the chip-design objective, inspects
measured design evidence through the Query Agent, dispatches a specialist with an
explicit budget, and evaluates returned candidates under matched conditions.
`chip_evolve/` is the root business-orchestration package behind `chip-evolve.py`
and `pyproject.toml`.

```mermaid
flowchart LR
    U[User / Frontend / CLI] --> C[Codex · Control Agent]
    C --> B[chip-evolve.py · chip_evolve/]
    B --> Q[Query Agent]
    Q --> DI[Data Interface SDK]
    DI --> DF[Data Foundation]
    B --> S[Flow · DPLEvolve · GoalEvolve · TimingECOAgent]
    S --> EF[Execution Foundation]
    EF --> T[Toolkits · ORFS / OpenROAD / Yosys / OpenSTA]
    T --> EF
    EF -->|registered artifacts| DF
    Q -->|cited findings| C
```

## 1. Nine-module layout and boundaries

The repository pins **nine Git submodules** in [SOURCE_MANIFEST.json](SOURCE_MANIFEST.json)
(five specialist agents and four infrastructure modules). `chip_evolve/` and the
external Control Agent (Codex) are not counted as submodules.

| Category | Module | Role | Boundary |
|---|---|---|---|
| Specialist Agent | `agent/query-agent/` | Design understanding, bottleneck diagnosis, evidence citations | Queries Data Foundation via Data Interface SDK; submits bounded analyses via EF |
| Specialist Agent | `agent/flow-agent/` | ORFS stage & recipe parameter search | Tuned ORFS configs; physical execution & measurement via EF + Toolkits |
| Specialist Agent | `agent/dplevolve/` | Detailed-placement C++ algorithm evolution | Pre-CTS placement edits; CTS/route resumed via shared physical adapter |
| Specialist Agent | `agent/goalevolve/` | OpenROAD C++ QoR optimization algorithm evolution | Teacher/Student loop on private OpenROAD builds; evaluated via EF |
| Specialist Agent | `agent/timing-eco-agent/` | Post-route timing ECO repair | Bounded local ECO operations on routed ODB/SDC/SPEF |
| Foundation | `execution-foundation/` | Scheduling, resource admission, process supervision, artifact store | HTTP `/kernel/*` API (`KernelClient`), SQLite runtime store |
| Foundation | `data-foundation/` | Snapshot import, design fact indexing, timing/engineering queries | HTTP API over SQLite snapshots |
| Foundation | `data-interface/` | Typed Python SDK (`EdaAiClient`) and read contracts | Pure client library; no daemon or database |
| Foundation | `toolkits/` | ORFS, OpenROAD, OpenSTA, Yosys command wrappers & parsers | Registered as EF plugins |

Modules communicate across **HTTP** and **installed Python wheels**. Each module
has its own `.venv` built from its pinned Git revision; root orchestration tests
never import internal submodule source trees directly.

## 2. Root orchestration layers (`chip_evolve/`)

`chip_evolve/` is organized into four packages with strict downward, acyclic
dependencies enforced by [root architecture tests](tests/test_root_architecture.py)
and [public boundary tests](tests/test_public_boundaries.py):

| Layer | Package | Modules | Responsibility |
|---|---|---|---|
| 0 | `core/` (19) | `artifact_inputs`, `candidates`, `clock`, `command_requests`, `comparison_facts`, `config`, `contracts`, `handoff_io`, `jobs`, `lifecycle`, `metrics`, `native_process`, `progress`, `proof_policy`, `resources`, `result_io`, `runtime`, `selection`, `toolchain` | Immutable business contracts, three-gate result validation, deployment config, named resource budgets, EF job/lifecycle primitives |
| 1 | `facts/` (6) | `code_evidence`, `design_facts`, `dpl_case`, `flow_recipe`, `source_snapshot`, `stage_facts` | Snapshot export/import, SDK verification, ORFS recipes, frozen source snapshots |
| 2 | `execution/` (5) | `delivery`, `eqy`, `logic`, `native_physical`, `physical` | Baseline/replay physical runs, Yosys/EQY equivalence proofs, deterministic checkpoint delivery |
| 3–4 | `workflow/` (17) | `candidate_facts`, `cli`, `commands`, `comparisons`, `continuation`, `diagnosis`, `dpl`, `eco`, `environment`, `flow`, `flow_delivery`, `flow_replay`, `goal`, `goal_replay`, `professional`, `recovery`, `validation` | CLI parsing, transaction locking, specialist dispatch & adapters, comparison, validation, recovery |

Every operation has **one canonical module owner**; `chip_evolve/__init__.py`
exports only the eleven public contract types from `chip_evolve.core.contracts`
with zero eager workflow imports.

### Single canonical owners

| Operation | Canonical Owner |
|---|---|
| CLI & business transaction dispatch | `workflow/cli.py` → `workflow/commands.py` → `workflow/professional.py` |
| Specialist adapters (uniform 6-arg boundary) | `workflow/flow.py`, `workflow/dpl.py`, `workflow/goal.py`, `workflow/eco.py` |
| Flow terminal collection & config recovery | `workflow/flow_delivery.py` (`collect_completed`, `collect_failed_evidence`, `recover_config`) |
| Snapshot export, import & SDK verification | `facts/design_facts.py` (`publish`, `import_snapshot`, `query_facts`) |
| ORFS source preparation & tool profile | `facts/flow_recipe.py` (`flow_source`, `tool_profile`) |
| Frozen source snapshots & native process | `facts/source_snapshot.py` & `core/native_process.py` |
| Physical runs, layout resume & delivery | `execution/physical.py` (`baseline`, `resume_layout`, `measure`) & `execution/delivery.py` (`finish`, `replay_checkpoint`) |
| Business request recovery | `workflow/recovery.py` (`recover`) |

## 3. Closed-loop workflow & three scientific gates

1. **Baseline (`orfs`)** — Bind RTL, SDC, Liberty, and pinned ORFS image; execute and measure post-route PPA.
2. **Diagnose (`diagnose`)** — Query Agent reads snapshots via `EdaAiClient` and writes a cited `DiagnosisContextRef`.
3. **Handoff & Dispatch (`run`)** — `professional.inspect_inputs` → `prepare_inputs` → `dispatch_prepared` validates source, objective, context, registered artifacts, and EF capacity before invoking the chosen specialist.
4. **Measure & Compare (`compare`)** — Compare candidate and reference only when units, SDC/Liberty hashes, image identity, corner, clock period, and propagated-clock settings agree.
5. **Independent Validation (`validate`)** — Prove logic equivalence (`yosys` or `eqy`) and independently replay physical execution.
6. **Adopt (`select`) or Recover (`resume`)** — Record adoption only with passing validation and satisfied constraints; `resume` recovers interrupted deliveries without restarting native searches.

Result validation separates three distinct decisions:

1. **Data Validity** (`result_io.py`, `contracts.py`): Reject `NaN`, `Inf`, missing required fields, or malformed types before any EDA submission or comparison.
2. **Constraint Feasibility** (`selection.py`): Finite measurements that miss PPA/DRV targets remain valid scientific evidence for comparison and diagnosis, with explicit violation names recorded.
3. **Validation & Adoption** (`validation.py`, `selection.py`): Independent proof + physical replay + constraint satisfaction + incumbent check govern formal adoption.

## 4. Public contracts & frontend integration surface

Import core contracts directly from `chip_evolve`:

- `ObjectiveRef` — Optimization goal, hard constraints, and frozen evaluation conditions.
- `DiagnosisContextRef` — Cited design facts, bottlenecks, and scope bindings.
- `Handoff` — Verified registered source artifacts and permitted specialist transformations.
- `SpecialistRequest` / `SpecialistReply` — Typed task budget, operation mode (`evolve` / `replay` / `framework`), execution state, and delivered candidates.
- `PhysicalResult` / `CandidateCollection` — Measured single checkpoint or multi-branch Flow candidate set (`evidence_only` preserved on failed/timed-out search).

Frontends (TUI/Web, unlocked after backend acceptance) integrate cleanly over:

- **Execution Foundation HTTP API** (`openroad_platform_client.KernelClient`): `/kernel/health`, `/kernel/runs`, `/kernel/runs/{id}/artifacts`, `/kernel/runs/{id}/logs`, `/kernel/runs/{id}/resources`.
- **Data Interface SDK** (`eda_ai_client.EdaAiClient`): `resolve_scope()`, `get_metrics()`, path/timing-overview queries, and object inspection against Data Foundation.
- **Root Business CLI** (`chip-evolve.py` / `chip-evolve`): JSON receipts per experiment under `var/instances/<name>/experiments/<design>/<key>/`.

## 5. Resource admission & queue concurrency

- **Toolchain layout**: `chip_evolve/core/profiles/orfs-common-v1.json` is the single layout definition compatible with the pinned Toolkits ORFS container.
- **Task budgets**: `chip_evolve/core/profiles/resources-v1.json` and `chip_evolve/core/resources.py` resolve explicit CPU, memory, process, thread, and timeout budgets, admitting tasks against live EF `/kernel/health` capacity (`budget_cpu_cores`, `budget_memory_bytes`).
- **Queue concurrency**: `admin/release/stack.py` scales default EF `--worker-concurrency` via `min(max(cpu_cores // 2, 2), 8)` (for example, 2 concurrent workers on a 4-core tutorial instance, 4 on an 8-core instance, or explicit `--workers N`), allowing independent tasks that fit the shared budget to progress concurrently without artificial single-worker serialization.
