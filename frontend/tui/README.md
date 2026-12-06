# ChipEvolve TUI

Start at **Home** for deployment health, design status, pending work, and Agent
Dialog. The four workspace cards open experiment, execution, specialist, and
snapshot details. The breadcrumb shows where you are. Use a terminal of at
least 100 × 30 and press `?` for the keyboard guide.

## Quickstart

Install the package and start it from the checkout root.

```sh
frontend/tui/.venv/bin/python -m pip install --no-deps --no-build-isolation -e frontend/tui
frontend/tui/.venv/bin/chipevolve-tui --config /path/to/local.json
```

`--config` starts an authenticated loopback BFF and enables local diagnosis and
controls. Connect to an existing BFF in read-only mode with `--bff-url`.

```sh
frontend/tui/.venv/bin/chipevolve-tui --bff-url http://127.0.0.1:18930
frontend/tui/.venv/bin/chipevolve-tui --bff-url http://127.0.0.1:18930 --token "$BFF_TOKEN"
```

Use `--design DESIGN_ID` for an initial design scope and `--poll-seconds SECONDS`
to change the five-second refresh interval. Press Enter to apply a design, run
status, or snapshot run filter. Clear the field to remove its filter. Use Left
and Right to scroll wide tables when a table has focus.

## Home and workspaces

| Key | Workspace |
| --- | --- |
| `1` | Home · system overview and Agent Dialog |
| `2` | Experiments · QoR leaderboard, comparison, and receipts |
| `3` | Execution · run stages, attempts, live logs, and timelines |
| `4` | Agents · specialist roster, saved experiment history, and workbench |
| `5` | Data · snapshots, timing paths, canonical metrics, and routing totals |

Press `c` on an experiment in Experiments or Agents to bind it and move focus
to Agent Dialog on Home. A pinned reference with a registered result is carried
into questions about other experiments in the same design. Type a question and
press Enter or click **Send**. Local mode runs `chip-evolve diagnose` against
the registered result and displays its answer and evidence citations.

| Console command | Action |
| --- | --- |
| `/help` | Show console commands |
| `/target design/key` | Bind a specific experiment |
| `/status` | Read live cluster status and summarize active or pending experiments |
| `/clear` | Clear the transcript |

## Auxiliary Controls

Press `a` to open controls. In local mode, select a run and confirm **Cancel**
or **Retry**, resume an experiment by design and key, or preview and submit a
dispatch. For a specialist dispatch, provide the key of a registered source
experiment in the same design. The CLI validates source compatibility and
strategy overrides. Use comma-separated `key=value` overrides for a one-off
strategy. The modal reports command output and exit codes, highlights exit
code 3 as `WorkPending`, and sends a summary to the Home transcript.

| Key | Action |
| --- | --- |
| `Esc` | Close a modal, leave an input, or return to Home from a workspace |
| `?` / `a` | Open Help / Auxiliary Controls |
| `r` / `/` | Refresh the active view / focus its filter or the Home dialog |
| `b` | Set or clear the reference experiment. Δ measures candidate minus reference. |
| `c` / `g` / `s` | Ask about an experiment / open its run / open its snapshot |
| `p` | Pause or resume the visible log tail in Execution |
| `q` | Close Help or quit the TUI |

Enter or click a row to open a run or snapshot, inspect a timing path, or
filter logs by attempt. Select **All attempts** in the tree to restore the
combined log. Timing-point delay is the difference in arrival time between
adjacent indexed data-path points. The status strip shows EF budgets and
displays `—` for live CPU and memory usage.
