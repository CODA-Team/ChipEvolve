# Backend release status

The single-host release includes five Agent modules and four infrastructure
modules. The [source manifest](SOURCE_MANIFEST.json) fixes their Git revisions.
Use the [quickstart](README.md#run-the-small-gcd-example) to install the workspace
and the [ASP-DAC walkthrough](docs/tutorial.md) to follow a design run.

## Verified in the local candidate

| Area | Evidence |
|---|---|
| Installation and checks | On Rocky Linux x86_64, the installer rejected a stale wheel bundle, rolled back a partial install and retried in the same checkout. The nine pinned modules rebuilt 11 project wheels and installed ten independent Python environments. The checks recorded 3,228 passes and six host-dependent skips across the workspace run and a GoalEvolve rerun with a complete C++17 toolchain. |
| GCD walkthrough | A four-core, 8 GiB instance ran GCD through ORFS and OpenROAD. The baseline and independent replay had zero route DRC. The SDK resolved three fact views, Yosys proved all 18 output bits, and selection recorded the baseline. Restarting delivered the original Run ID and the same 13 execution records. |
| Scheduling and service ownership | EF reports the effective CPU and memory budget. Startup detects a different fact database. Stop checks active work at the port belonging to the recorded EF process. |
| Specialist handoff | The GCD records cover Query evidence, Flow candidate delivery, DPL placement handoff, Goal recovery and Timing ECO. A separate local ECO fix preserves the timing reports with read-only `/tmp`. The [dispatch table](agent/README.md) describes the supported input and operation for each Agent. |

## Open release work

- Synchronize the validated module commits to the authorized branches before
  updating the root gitlinks. Verify the intended root revision from a public
  clone after synchronization. The local Data Foundation fix `d3a5079` now
  returns a Run ID for queued timing analysis with selected fields. Its wheel
  passed all 386 Data Foundation tests, including read-only polling and explicit
  import before reading the child snapshot. A real OpenROAD query against the
  qualified GCD checkpoint kept the same Run ID after DF restarted, registered
  one result bundle, and returned two setup and two hold paths after import.
- Record the written Timing ECO redistribution permission alongside its
  [upstream attribution](agent/timing-eco-agent/NOTICE).
- Confirm the backend acceptance scope with the owner. The recorded specialist
  evidence includes native searches, saved-result replays and recovery. Current
  cold multi-candidate search and full paper-scale comparisons have their own
  acceptance scope.
- Frontend work follows backend acceptance.

The [engineering history](docs/release/2026-12-03/ENGINEERING_HISTORY.md)
holds previous slice reports and evidence links. Older audits and experiments
are indexed in [archive](archive/README.md). Local logs, databases, wheels and
experiment results live under the configured `var/` instance.
