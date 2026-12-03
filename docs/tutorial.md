# ASP-DAC backend walkthrough

Follow one GCD circuit from Verilog to an OpenROAD physical result you can
inspect in Python via `KernelClient` and `EdaAiClient`. The walkthrough runs
on a single local instance with the Nangate45 cell library and requires no LLM
API account for baseline, SDK inspection, validation, adoption, and recovery.

| What you want to do | Entry point | Code owner |
|---|---|---|
| Start, inspect, validate, adopt, or resume | `chip-evolve.py` | [`chip_evolve/workflow/cli.py`](../chip_evolve/workflow/cli.py) |
| Inspect queue state, reservations, and artifacts | `KernelClient` (`/kernel/*`) | [`execution-foundation/`](../execution-foundation/) |
| Query PPA metrics, timing paths, and design facts | `EdaAiClient` SDK | [`data-interface/`](../data-interface/) |
| Understand fact export, import, and snapshot scopes | Data Foundation & Toolkits | [`chip_evolve/facts/design_facts.py`](../chip_evolve/facts/design_facts.py) |
| Diagnose bottlenecks and run a specialist | Codex + Query Agent + Specialist | [`agent/README.md`](../agent/README.md) |

## 1. Install and start the local stack

Follow the [GCD quickstart](../README.md#run-the-small-gcd-example) to install the
pinned wheels, prepare the ORFS SIF, and initialize `gcd-demo` with
`--cpu-cores 4 --memory-gib 8` (default worker concurrency scales to 2). Start the
stack and verify EF capacity before submitting work:

```bash
admin/.venv/bin/python - <<'PY'
import json
from pathlib import Path

from openroad_platform_client import KernelClient

config = json.loads(Path("var/instances/gcd-demo/local.json").read_text())
health = KernelClient(config["kernel_url"]).health()
budget = health["capacity"]
print(f'{budget["budget_cpu_cores"]} CPU cores, '
      f'{budget["budget_memory_bytes"] / (1 << 30):g} GiB')
print("Workers:", len(health["workers"]), "Queued:", health["queue"]["queued"])
PY
```

Run the GCD baseline:

```bash
local_config=var/instances/gcd-demo/local.json
python3 chip-evolve.py --config "$local_config" run \
  --design gcd --capability orfs --key baseline --seconds 300
```

## 2. Inspect runs, artifacts, and design facts

```bash
admin/.venv/bin/python - <<'PY'
import json
from pathlib import Path

from eda_ai_client import EdaAiClient
from openroad_platform_client import KernelClient

instance = Path("var/instances/gcd-demo")
config = json.loads((instance / "local.json").read_text())
result = json.loads((instance / "experiments/gcd/baseline/result.json").read_text())

kernel = KernelClient(config["kernel_url"])
print("Physical run:", kernel.run(result["physical_run_id"])["status"])
artifacts = kernel.artifacts(result["physical_run_id"])
print("Physical artifact kinds:", sorted({row["kind"] for row in artifacts}))

data = EdaAiClient(config["data_url"], config["kernel_url"])
for view, snapshot in result["snapshot_ids"].items():
    scope = data.resolve_scope(snapshot_id=snapshot)["scope"]
    assert scope["run_id"] == result["run_id"]
    print(view, snapshot)

response = data.get_metrics(
    run_id=result["run_id"],
    snapshot_id=result["snapshot_ids"]["orfs"],
    stage="finish",
)
metrics = {row["name"]: row for row in response["data"]["metrics"]}
for name in ("WS", "POWER_TOTAL", "AREA"):
    metric = metrics[name]
    assert metric["status"] == "available"
    print(name, metric["value"], metric["unit"])
PY
```

You can also query fresh setup/hold path facts directly on the OpenSTA snapshot
through Data Foundation's `timing-overview` endpoint (including asynchronous
queued execution with `wait_seconds=0`, status polling, explicit snapshot import,
and field-projected retrieval keeping the original Run ID).

## 3. Validate, adopt, and recover across restarts

```bash
baseline=var/instances/gcd-demo/experiments/gcd/baseline/result.json
python3 chip-evolve.py --config "$local_config" validate \
  --result "$baseline" --against "$baseline" --key baseline-proof
python3 chip-evolve.py --config "$local_config" select \
  --result "$baseline" \
  --validation var/instances/gcd-demo/experiments/gcd/baseline-proof/validation.json \
  --reason 'Tutorial baseline independently verified'

python3 admin/release/stack.py stop --config var/gcd-stack.json
python3 admin/release/stack.py start --config var/gcd-stack.json
python3 chip-evolve.py --config "$local_config" resume --design gcd --key baseline
python3 admin/release/stack.py stop --config var/gcd-stack.json
```

`resume` returns the original `run_id` without submitting a new EDA run.
