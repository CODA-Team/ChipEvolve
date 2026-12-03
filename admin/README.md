# Install and operate the platform

Start with the [quickstart](../README.md). This directory owns installation,
release packaging, and local service lifecycle; business commands start at
[`chip-evolve.py`](../chip-evolve.py).

| Files | Responsibility |
|---|---|
| `checkout_modules.sh` | Initialize and check out the nine Git submodules at their pinned commits. |
| `bootstrap.py`, `package_release.py`, `install_workspace.py`, `requirements-constraints.txt` | Verify pinned commits, build project wheels, and install ten isolated `.venv` environments. |
| `release/stack.py` | Initialize, prepare GCD inputs, start, inspect, and safely stop a named EF/DF instance. |
| `release/gcd_flow.py` | Shared GCD physical recipe, with an optional native Flow binding. |
| `release/profile_bridge.py` | Stdlib bridge querying `chip_evolve.core.toolchain` / `resources` through the installed client Python. |
| `release/prepare_dpl.py`, `release/prepare_goal.py`, `release/native_toolchain.py` | Prepare C++ specialist bindings after checking live EF capacity. |
| `release/build_arm_orfs.sh`, `release/package_arm_orfs.sh` | Build the pinned ORFS/OpenROAD container on `aarch64`. |

## Installation & lifecycle notes

- `bootstrap.py` checks clean module checkouts against `SOURCE_MANIFEST.json` and wheel build commits before creating `.venv` directories. If an install fails partway through, the installer cleans up partial environments and keeps logs under the `--output` directory.
- `release/stack.py init` scales default `--workers` via `min(max(cpu_cores // 2, 2), 8)` when `--workers` is not specified, matching EF's shared CPU/memory admission rather than forcing single-worker serialization.
- `release/stack.py start` verifies EF's `/kernel/health` (`state_root` and capacity) and DF's `/health` (writable snapshot database). `stop` refuses to kill EF while queued/running tasks exist.
- Run `python3 dev.py root check` for root dependency, Ruff lint/format, and all `tests/test_*.py` checks. Maintained test drivers live in [`tests/support/`](../tests/support/).
- Legacy archived files are documented in [`docs/history.md`](../docs/history.md).
