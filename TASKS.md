# Backend release status

The single-host release consists of the `chip_evolve/` root orchestration
package and nine pinned Git submodules (5 specialist agents + 4 foundation
modules) listed in [SOURCE_MANIFEST.json](SOURCE_MANIFEST.json). Use the
[quickstart](README.md#run-the-small-gcd-example) to install and the
[ASP-DAC walkthrough](docs/tutorial.md) to run the end-to-end tutorial.

## Consolidated & verified

| Area | Status |
|---|---|
| Repository & packaging | Clean working tree on `engineering/release-20261203`; legacy archive files moved out of active HEAD to Git tag `archive-2026-12-03` ([docs/history.md](docs/history.md)); standard root `pyproject.toml` added. |
| Root orchestration & contracts | Compatibility shims removed; `chip_evolve/__init__.py` exports the 11 typed public contracts cleanly; single canonical owner per operation; strict layer & public-boundary gates pass. |
| Resource budgets & queue concurrency | `admin/release/stack.py` scales default EF worker concurrency (`min(max(cpu_cores // 2, 2), 8)`); `chip_evolve/core/resources.py` removes hardcoded 64 GiB build rejections, fixes `flow-replay` CPU inheritance, and keeps recovery resilient to preset tuning. |
| Module bugfixes integrated | Data Foundation `d3a5079` (preserves Run ID and field filters on queued `timing-overview` handoff) and TimingECOAgent `fb956e3` (uses managed `TMPDIR` tempfiles for timing reports) integrated into `SOURCE_MANIFEST.json`. |
| Installation & checks | Offline wheel rebuild and 10-project `dev.py all check` suite + live 4-core/8-GiB GCD walkthrough (baseline, SDK/DF timing query, EQY/Yosys + replay validation, adoption, restart & resume). |

## Remaining release & handoff items

- Push the local commits (`engineering/release-20261203`, `modules/data-foundation`, `modules/timing-eco-agent`, and updated `SOURCE_MANIFEST.json`) to authorized branches on GitHub after owner confirmation.
- Confirm TimingECOAgent upstream redistribution notice in `agent/timing-eco-agent/NOTICE` prior to public release.
- Begin frontend (TUI / Web) development once the owner signs off on the 10-item backend maturity checklist.
