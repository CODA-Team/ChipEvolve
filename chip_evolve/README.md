# Root orchestration (`chip_evolve/`)

Start with these three files to trace any business command:

1. [`workflow/cli.py`](workflow/cli.py): parses CLI arguments into typed command requests.
2. [`workflow/commands.py`](workflow/commands.py): acquires experiment locks, runs transactions, and prints compact JSON receipts.
3. [`workflow/professional.py`](workflow/professional.py): inspects source/objective/diagnosis bindings, materializes facts, builds handoffs, and dispatches specialists.

## Package layers

| Package | Owns |
|---|---|
| `core/` (19 modules) | Public contracts (`contracts.py`), JSON/metric validation (`result_io.py`, `handoff_io.py`), selection/proof policies, deployment config, named resource budgets (`resources.py`), toolchain profile (`toolchain.py`), EF job/lifecycle helpers |
| `facts/` (6 modules) | Design fact export/import/SDK verification (`design_facts.py`), stage facts, ORFS recipes (`flow_recipe.py`), DPL cases, code candidate evidence, frozen source snapshots (`source_snapshot.py`) |
| `execution/` (5 modules) | Baseline/replay physical execution (`physical.py`), Yosys/EQY logic equivalence (`logic.py`, `eqy.py`), native GRT execution (`native_physical.py`), deterministic checkpoint delivery (`delivery.py`) |
| `workflow/` (17 modules) | CLI & command handlers, specialist adapters (`flow.py`, `dpl.py`, `goal.py`, `eco.py`), Flow terminal delivery (`flow_delivery.py`), diagnosis, comparison, validation, continuation, and recovery |

Dependencies point strictly to the same or a lower layer without cycles, enforced
by [`tests/test_root_architecture.py`](../tests/test_root_architecture.py).

## Public contracts & key invariants

- `chip_evolve/__init__.py` exports the 11 core contract types from `core/contracts.py` without importing `workflow/` eagerly.
- `result_io.py` and `handoff_io.py` reject `NaN`, `Inf`, missing required fields, and malformed types before EDA submission, while retaining finite out-of-spec results as diagnostic evidence.
- Specialist promotion, independent validation (`validate`), and platform adoption (`select`) remain separate decisions.
- `core/resources.py` resolves named presets from `core/profiles/resources-v1.json`, honors explicit budget overrides, and checks total capacity against EF `/kernel/health` before dispatch.
- `workflow/recovery.py` resumes saved tasks and deterministic deliveries without restarting native model searches.

See [Architecture](../ARCHITECTURE.md) and [Engineering status](../TASKS.md) for the
full system diagram and verification scope.
