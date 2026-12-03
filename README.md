# ChipEvolve

ChipEvolve is a modular Agentic EDA backend connecting a Control Agent (Codex)
to OpenROAD, ORFS, Yosys, and OpenSTA through typed contracts, isolated Python
module environments, and reproducible artifact/fact services.

```text
ChipEvolve/
├── pyproject.toml           # Root package metadata, Ruff & Pytest configuration
├── chip-evolve.py           # CLI entry point for experiments, diagnosis & validation
├── chip_evolve/             # Root orchestration package
│   ├── __init__.py          # Public typed contracts
│   ├── core/                # Contracts, resource budgets, selection rules, EF jobs
│   ├── facts/               # Snapshot export/import, ORFS recipes, source snapshots
│   ├── execution/           # Physical runs, Yosys/EQY proof, checkpoint delivery
│   └── workflow/            # CLI, commands, specialist adapters, validation, recovery
├── admin/                   # Bootstrap, wheel packaging, stack lifecycle & GCD setup
├── tests/                   # Root architecture, boundary, and workflow regressions
├── docs/                    # ASP-DAC backend walkthrough & archive history guide
├── agent/
│   ├── query-agent/         # Analysis Agent: cited design facts & diagnosis
│   ├── flow-agent/          # Flow parameter & constraint search
│   ├── dplevolve/           # Detailed-placement C++ algorithm evolution
│   ├── goalevolve/          # OpenROAD QoR algorithm evolution
│   └── timing-eco-agent/    # Post-route timing ECO repair
├── execution-foundation/    # Job scheduler, resource admission & artifact store
├── data-foundation/         # Design fact snapshots & STA/engineering query service
├── data-interface/          # Python SDK (`EdaAiClient`)
└── toolkits/                # ORFS, OpenROAD, OpenSTA & Yosys tool adapters
```

Read [ARCHITECTURE.md](ARCHITECTURE.md) for the full layering, canonical module
owners, contracts, and frontend interfaces. See [agent/README.md](agent/README.md)
for the specialist dispatch table and [TASKS.md](TASKS.md) for current release
verification status.

## Run the small GCD example

Follow the [ASP-DAC backend walkthrough](docs/tutorial.md) from stack startup to
SDK queries, validation, adoption, and recovery.

### Prerequisites

- Linux (`x86_64` or `aarch64`), Git, Python 3.12 with `venv`, Apptainer
- An ORFS Apptainer image (`ORFS_SIF`) containing ORFS `5105b0a77` and OpenROAD `27288f5c90`

```bash
git clone --branch engineering/release-20261203 https://github.com/CODA-Team/ChipEvolve.git
cd ChipEvolve
```

Pull the qualified x86_64 ORFS image under `var/toolchain/`:

```bash
mkdir -p var/toolchain
apptainer pull var/toolchain/orfs.sif docker://openroad/orfs@sha256:212127afc6538596e9c819ecea4830ec7edb76e2fca51f8dcd741c772558d4e0
export ORFS_SIF="$PWD/var/toolchain/orfs.sif"
```

On `aarch64`, build the matching native SIF using `admin/release/build_arm_orfs.sh`
and `admin/release/package_arm_orfs.sh`.

### Install and run

```bash
bash admin/checkout_modules.sh
python3 admin/bootstrap.py --output var/bootstrap

python3 admin/release/stack.py init --workspace . --instance gcd-demo \
  --image "$ORFS_SIF" --config var/gcd-stack.json --cpu-cores 4 --memory-gib 8
python3 admin/release/stack.py prepare-gcd --config var/gcd-stack.json
python3 admin/release/stack.py start --config var/gcd-stack.json

local_config=var/instances/gcd-demo/local.json
python3 chip-evolve.py --config "$local_config" run \
  --design gcd --capability orfs --key baseline --seconds 300
python3 chip-evolve.py --config "$local_config" show \
  --result var/instances/gcd-demo/experiments/gcd/baseline/result.json
```

`admin/bootstrap.py` verifies all 9 pinned submodules against
[SOURCE_MANIFEST.json](SOURCE_MANIFEST.json), builds project wheels from committed
sources, and installs 10 isolated `.venv` environments. For offline installs, pass
`--dependencies /path/to/wheels` (for example `var/wheel-cache`).

`stack.py init` automatically scales `--workers` with `--cpu-cores`
(`min(max(cpu_cores // 2, 2), 8)`, so 4 cores runs up to 2 concurrent attempts
when their reservations fit within the shared budget).

### Verify, adopt, and recover

```bash
baseline=var/instances/gcd-demo/experiments/gcd/baseline/result.json
python3 chip-evolve.py --config "$local_config" validate \
  --result "$baseline" --against "$baseline" --key baseline-proof
python3 chip-evolve.py --config "$local_config" select \
  --result "$baseline" \
  --validation var/instances/gcd-demo/experiments/gcd/baseline-proof/validation.json \
  --reason 'Baseline independently verified; no optimization gain claimed'
python3 chip-evolve.py --config "$local_config" resume --design gcd --key baseline
python3 admin/release/stack.py stop --config var/gcd-stack.json
```

## Try specialists (Timing ECO, Flow, DPL, Goal)

- **Timing ECO**: pass `--eco-python "$PWD/agent/timing-eco-agent/.venv/bin/python"`
  to `prepare-gcd`, run `diagnose --result "$baseline"` (requires signed-in Codex CLI),
  then `run --design gcd --capability eco --source "$baseline" --context "$CONTEXT_JSON" --key eco-one --rounds 1 --seconds 240`.
- **Native Flow**: pass `--flow` to `prepare-gcd` (keep workspace path free of spaces
  for ORFS Makefiles), then run `run --design gcd --capability flow --flow-recipe source ...`.
- **DPLEvolve & GoalEvolve**: initialize with `--cpu-cores 8 --memory-gib 64` for cold
  OpenROAD C++ builds, prepare bindings with `admin/release/prepare_dpl.py` and
  `admin/release/prepare_goal.py`, then dispatch `--capability dpl|goal`.

## Check the workspace

Run all 10 project checks (dependency integrity, lint, formatting, type checks,
and unit/integration suites):

```bash
python3 dev.py all check
```

GoalEvolve C++17 unit tests require a complete `c++` toolchain on `PATH` (or run
inside the ORFS container via `apptainer exec "$ORFS_SIF" python3 dev.py goalevolve check`).

Historical pre-release code and slice logs remain accessible in Git via
[docs/history.md](docs/history.md). See [admin/README.md](admin/README.md) for
installation and stack scripts, and [LICENSE](LICENSE) for licensing terms.
