# Agent dispatch

Consult this table when calling ChipEvolve as the Control Agent. First use
`chip-evolve.py --config CONFIG diagnose --result RESULT` to obtain cited facts
and a professional context. Pass the selected agent an explicit source result,
objective, context, and time budget. Choose the narrowest change that the
evidence supports.

| Agent and entry | Choose it when | Required input and permitted change | Check the return |
| --- | --- | --- | --- |
| [Query Agent](query-agent/docs/investigation.md), `diagnose` | A baseline or comparison needs evidence about timing, power, area, or a failed run. | Registered result and its snapshots. It can query through the SDK and request bounded analyses within its configured permissions. The result separates facts, hypotheses, and evidence gaps. | Check the design, run, snapshots, citations, and any remaining gaps. |
| [Flow Agent](flow-agent/RUNNING.md), `run --capability flow` | The evidence points to a change in the ORFS recipe, stage settings, or optimization parameters. | A reference result with its ORFS recipe and stage artifacts. The deployment binds the Flow source, interpreter, and tool profile. Changes are to flow parameters and constraints within the authorized objective. | Compare routed candidates against the frozen reference. Keep the stage execution record and any candidate rejections. |
| [DPLEvolve](dplevolve/AGENTS.md), `run --capability dpl` | Detailed placement, legalization, or refinement is the mechanism to change. | The source run's pre-CTS placement inputs, a DPL case, seed source, and compatible OpenROAD core. The controller prepares each private Student source from the Teacher assignment. Each Student edits the detailed-placement C++ extension and uses the generated trial helpers to build and evaluate through EF. | Verify that CTS and routing used the returned placement, then compare the final metrics. |
| [GoalEvolve](goalevolve/README.md#chipevolve-local-integration), `run --capability goal` | The diagnosed timing, power, or area problem calls for changing an OpenROAD optimization algorithm. | A registered design checkpoint, a compatible OpenROAD source seed, the benchmark and checker inputs, matching technology data, and a campaign profile. Its Teacher/Student loop edits bounded OpenROAD C++ mechanisms. | Check the native validity results and identify the source and binary that produced the candidate. Compare the routed and measured result against the objective. |
| [TimingECOAgent](timing-eco-agent/PLATFORM.md), `run --capability eco` | Post-route evidence supports a local timing repair with an available ECO operation. | Registered routed ODB, SDC, and SPEF, matching libraries, and a native ECO binding. Edits use the permitted local ECO operations. | Inspect the original and returned setup/hold metrics, electrical checks, and route validity. The best checkpoint can be the input. |

For a source run that already meets the objective, keep the reference unless a
specific improvement is supported. If the required input, proof, or deployment
binding is missing, use the missing item to explain why the agent cannot be
dispatched. If a job failed before producing a result, use `status` or `watch`
to inspect its Execution Foundation run and artifacts. `orfs` is the baseline
and physical execution capability.

## CLI commands

Run `python3 chip-evolve.py --config CONFIG COMMAND`. Each command accepts
`--help`.

| Command | Options | Purpose |
| --- | --- | --- |
| `diagnose` | `--result`, `--against`, `--question`, `--seconds`, `--steps`, `--analyses` | Investigate a registered result and optionally compare it with a reference. Export confirmed facts with resolvable citations for specialist dispatch. |
| `run` | `--design`, `--capability`, `--key`, `--source`, `--objective`, `--context`, `--code-source`, `--seconds`, `--rounds`, `--candidates`, `--flow-recipe`, `--environment`, `--operation` | Run an ORFS baseline or dispatch a native specialist. |
| `compare` | `--result`, `--against` | Compare measured results under matching conditions. |
| `candidates` | `--reference`, `--result` (repeatable), `--key` | Build a cited brief from candidate results and their reference. |
| `collect-flow` | `--design`, `--key`, `--allow-failed-evidence` | Recover completed Flow candidates. The flag also admits terminal failed or timed-out campaigns with verifiable evidence. Their collection is written to `completed-evidence/result.json` with the original execution state. |
| `validate` | `--result`, `--against`, `--key` | Independently verify a saved result against the reference. |
| `select` | `--result`, `--reason`, `--validation` | Record adoption using a passing validation receipt for the selected result. |
| `resume` | `--design`, `--key` | Recover an existing experiment's execution or delivery from saved state. |
| `continue-goal` | `--result`, `--context`, `--key`, `--seconds` | Run one round from a qualified Goal source parent with completed power targets. The diagnosis snapshot must belong to the source result. The default budget is 21,600 seconds. |
| `status` | `--design` | Inspect experiments, active jobs, and recorded native progress. |
| `watch` | `--design`, `--run-id` | Observe an Execution Foundation run for the design. |
| `show` | `--result` | Display a saved result. |
| `leaf` | `--request` | Internal execution worker entry point with a prepared request. |

`diagnose` defaults to 600 seconds, 12 steps, and up to 2 new analysis jobs.
Query runs supplemental analyses through Execution Foundation and imports the
facts before citing them. Set `--analyses 0` to use existing facts only. The
deployment's `query` section can override `model` (default `codex`), `codex_mode`
(default `hosted`), `max_tool_calls` (128), and `max_read_bytes` (1,048,576).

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
methods. `--code-source` selects an existing measured DPL or Goal code result
for `--operation replay`. `--environment` selects a qualified environment
receipt, with the deployment's design-specific receipt used by default when
configured. Flow defaults to `--flow-recipe source`, which reconstructs the
registered ORFS recipe. `--flow-recipe legacy` uses the deployment's Flow tree.
`--candidates` sets the Flow batch width or the DPL and Goal Student count.
Goal uses the first requested Students in the campaign template and checks
that the template has enough slots.

The deployment's `professional` bindings expose the native controls below.

| Binding | Controls |
| --- | --- |
| `flow` | `objective` (`TNS_EVAL`), `selection` (`gwtw`), `agentic`, `predictor`, and `fresh` (all enabled), and `extra_args` (a list of native arguments). Native predictor mode requires `TNS_EVAL`. |
| `dpl` | `max_parallel` (the smaller of the candidate count and 4), `start_kind`, `runtime_multiplier`, `physical_timeout_seconds` (3,600), and `build_timeout_seconds` (5,400). The campaign deadline still bounds delegated work. |
| `goal` | `repository_graph` (`on`), `target_metrics`, and `promotion_policy`. |
| `eco` | `path_group` (`all`). |

Each module maintains its own runtime instructions and controller. Its
`AGENTS.md` guides work on its source code.

| Agent | Runtime instructions | Controller |
| --- | --- | --- |
| Query | [Investigation skills](query-agent/src/query_agent/skills) and [prompts](query-agent/src/query_agent/prompts) | [Investigation workflow](query-agent/docs/investigation.md) |
| Flow | [Prompts](flow-agent/flow/prompts.py) and [model settings](flow-agent/flow/drp_config.json) | [Native driver](flow-agent/flow/maindriver.sh) |
| DPL | [Teacher and Student templates](dplevolve/prompt_templates/teacher_loop) | [Platform workflow](dplevolve/scripts/platform) |
| Goal | [Teacher](goalevolve/goalevolve/agents/teacher.py) and [Student](goalevolve/goalevolve/agents/codex_student.py) | [Native CLI](goalevolve/goalevolve/cli.py) |
| ECO | [Expert instructions](timing-eco-agent/prompts/AGENTS.md) | [Native controller](timing-eco-agent/src/main_orch.py) |
