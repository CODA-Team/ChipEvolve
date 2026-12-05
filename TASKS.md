# Backend release status

The single-host release consists of the `chip_evolve/` root orchestration
package and nine pinned Git submodules (5 specialist agents + 4 foundation
modules) listed in [SOURCE_MANIFEST.json](SOURCE_MANIFEST.json). Use the
[quickstart](README.md#run-the-small-gcd-example) to install and the
[ASP-DAC walkthrough](docs/tutorial.md) to run the end-to-end tutorial.

## Consolidated backend on `main`

| Area | Status |
|---|---|
| Repository & packaging | `main` contains the consolidated `v0.2.0-backend` release and the follow-up foundation pin updates. Legacy files are available at `archive-2026-12-03`. The root package uses `pyproject.toml`. [Archive history](docs/history.md) |
| Root orchestration & contracts | Compatibility shims removed; `chip_evolve/__init__.py` exports the 11 typed public contracts cleanly; single canonical owner per operation; strict layer & public-boundary gates pass. |
| Resource budgets & queue concurrency | `admin/release/stack.py` scales default EF worker concurrency (`min(max(cpu_cores // 2, 2), 8)`); `chip_evolve/core/resources.py` removes hardcoded 64 GiB build rejections, fixes `flow-replay` CPU inheritance, and keeps recovery resilient to preset tuning. |
| Module bugfixes integrated | Data Foundation `d3a5079` (preserves Run ID and field filters on queued `timing-overview` handoff) and TimingECOAgent `fb956e3` (uses managed `TMPDIR` tempfiles for timing reports) integrated into `SOURCE_MANIFEST.json`. |
| Installation & checks | Offline wheel rebuild and 10-project `dev.py all check` suite + live 4-core/8-GiB GCD walkthrough (baseline, SDK/DF timing query, EQY/Yosys + replay validation, adoption, restart & resume). |

## Specialist orchestration & config-unblocking release

- **Query (`4e98209`)**: Fixes multiview role assignment by distinct `run_id`, persists CLI `--steps` into `InvestigationBudget`, lifts artificial budget/timeout caps, and validates exported evidence packages before publishing diagnosis receipts.
- **Flow (`5a94342`)**: Passes `stage_timeout_seconds` to EF leaves, isolates CP0 feedback publication failures, respects `DRP_SDC_TEMPLATE` / ASAP7 JPEG SDC selection, exposes `collect-flow --allow-failed-evidence`, and unblocks native Flow CLI options.
- **DPL (`1769fa4`)**: Binds EF tasks to platform `design_id` while keeping ORFS nickname for native paths, restores 4 default Students and flexible `max_parallel`, and exposes build/physical timeouts, `start_kind`, and `runtime_multiplier`.
- **Goal (`28b18d8`)**: Rejects non-finite (`NaN`/`Inf`) native metrics, preserves fixed-source replay timing targets, verifies continuation snapshot binding, and exposes flexible `--candidates` (Students), `target_metrics`, `promotion_policy`, and `repository_graph`.
- **Timing ECO (`4015c57`)**: Supports configurable `TIMINGECO_PATH_GROUP` (platform default `all`, 8 default rounds) to eliminate the `reg2reg`-only blind spot.
- **Toolkits (`b658731`)**: Raises `openroad-data.plugin.json` `default_timeout_seconds` from `3600` to `28800` so long ORFS/Flow/DPL/Goal tasks are not silently truncated at 1 hour.
- **Control plane & docs**: Synchronizes [agent/README.md](agent/README.md) with `chip-evolve.py --help` under automated CLI-doc parity tests.
- **Full verification**: Rebuilt & reinstalled updated offline wheels and passed the full 10-project `dev.py all check` suite on host with GCC 13 (**3,292 passed, 71 subtests passed, 0 failed**).

## Remaining release & handoff items

- Confirm TimingECOAgent upstream redistribution notice in `agent/timing-eco-agent/NOTICE` prior to public release.
- Begin frontend (TUI / Web) development once the owner signs off on the 10-item backend maturity checklist.
