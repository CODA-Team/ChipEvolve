# ASP-DAC backend walkthrough

Follow one GCD circuit from a Verilog design to an OpenROAD result you can
inspect in Python. The example uses one local instance and the Nangate45 cell
library. You can complete it before setting up a model account.

| What you want to do | Use | Where to read the code |
|---|---|---|
| Start, inspect or resume an experiment | `chip-evolve.py` | [CLI and commands](../chip_evolve/workflow/cli.py) |
| See what is running, what is waiting, and which files it produced | Execution Foundation through `KernelClient` | [Execution Foundation](../execution-foundation/) |
| Read timing, power, area and design objects | Data Interface through `EdaAiClient` | [Data Interface](../data-interface/) |
| Find out how an artifact became a design fact | Data Foundation and Toolkits | [Fact publication](../chip_evolve/facts/design_facts.py) |
| Choose an optimization based on evidence | Codex, the Analysis Agent and a specialist | [Agent dispatch table](../agent/README.md) |

## 1. Install and run

Use the [GCD quickstart](../README.md#run-the-small-gcd-example) to install the
pinned wheels, prepare the ORFS image and start `gcd-demo`. For a classroom
instance, initialize the stack with `--cpu-cores 4 --memory-gib 8`. This covers
the baseline and independent proof. To try Timing ECO later, use its
[preparation command](../README.md#try-the-timing-eco-handoff) in place of the
default `prepare-gcd` command. Start the stack and check its budget before
submitting the circuit.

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
print("Queued stages:", health["queue"]["queued"])
PY
```

The budget gives the total CPU and memory available to the scheduler. Current
jobs can temporarily reserve part of it. The fresh instance shows 4 cores,
8 GiB and zero queued stages. Now run the quickstart's `chip-evolve.py run`
command.

ORFS runs OpenROAD and organizes its stages. During routing, OpenROAD decides
where to place the wires connecting cells. The running instance stores its
configuration and results under `var/instances/gcd-demo/`. The baseline
`result.json` records a physical run, a measured run and three fact snapshots.
An ODB is the saved state OpenROAD can load. A snapshot is a queryable view
derived from registered results.

## 2. Inspect the results

From the repository root, use the installed SDK and execution client.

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

Use the physical run ID to read EDA logs, reservations and output files. Use
the measured run and snapshot IDs to read comparable design facts. A frontend
can use the same SDK methods and EF read endpoints. These two services own the
run catalogue and the fact catalogue respectively. The SDK returns canonical
metric names and units. `WS` is setup worst slack.

## 3. Verify and recover

Run the quickstart's `validate` and `select` commands. Validation checks the
design logic and independently replays the physical work. Selection records
your decision and reason.

Stop the stack and start it again with the same `var/gcd-stack.json`. Then run
the quickstart's `resume` command. It should return the original baseline run ID
without submitting another physical run. If you enabled Timing ECO when preparing
the instance, you can now hand the routed result and a cited Analysis Agent
diagnosis to it. Stop the local stack when you finish.
