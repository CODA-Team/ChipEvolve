# Backend engineering history through December 3, 2026

See the [release status](../../../TASKS.md) for current checks and open work. Paths written as code in this record are relative to the original repository root.

The release candidate starts from `b6cfd1d`. Its nine modules are fixed by the
root gitlinks and [source manifest](../../../SOURCE_MANIFEST.json). The local
`engineering/baseline-b6cfd1d` tag retains the original engineering baseline.
Use the [quickstart](../../../README.md) to install the candidate and the
[dispatch table](../../../agent/README.md) to choose a specialist.

## Release checks

| Area | Evidence |
|---|---|
| Source and environment | A fresh GitHub checkout of `e5dbcac` verified all nine module revisions and trees, rebuilt 11 wheels, and installed ten separate Python environments. With the same module pins and environments, the public `7829863` revision passed 2,564 tests with one host-dependent skip in `python3 dev.py all check`. |
| Rocky Linux x86_64 | The same checkout ran GCD through ORFS and OpenROAD with a four-core, 12 GiB stack. The routed result had zero DRC violations. The SDK resolved the three fact views to `run-63fae3749035403b90cac10fb909f616` and found the original EF artifacts. Recovery returned the same run ID. |
| openEuler 24.03 x86_64 | A fresh GitHub checkout of `874b666` installed all ten environments in openEuler and used its Apptainer package `1.1.6-2.oe2403`. GCD delivered three fact views and registered artifacts with zero route DRC. Slack matched Rocky, and recovery returned `run-7a7d37837c794f9aaf941001df9b9dea`. This check used rootless Podman in privileged container mode for Apptainer's nested mounts. |
| Linux ARM64 | A fresh GitHub checkout of `2d622f3` on native ARM64 installed all ten environments and repackaged the cached native ORFS build with KLayout 0.30.12 discoverable on PATH. GCD completed through GDS. It delivered three fact views and registered EF artifacts with zero route DRC. Recovery returned `run-25e9ba43c0c54a1a8a5e2e1ba1c155bf`. [Run](https://github.com/CODA-Team/ChipEvolve/actions/runs/44749175211) · [Receipts](https://github.com/CODA-Team/ChipEvolve/actions/runs/44749175211/artifacts/14634877326) |
| Licensing | The root project and Data Interface use MIT. TimingECOAgent is in the first release, with its upstream attribution in its [NOTICE](../../../agent/timing-eco-agent/NOTICE). The maintainer confirmed redistribution permission. Its written record is pending. |

## Specialist checks on GCD

| Specialist | Measured behavior |
|---|---|
| Query Agent | Requested a bounded new timing analysis through EF, imported its facts, and cited the new setup/hold path. The SDK also returned the exact SPEF record bytes for a routed net, verified against the registered artifact. |
| Flow Agent | Two native rounds made 17 successful model calls. The second round used first-round evidence. All six delivered candidates had zero route DRC violations and four met the configured constraints. After a shared host lock delayed one measurement, two recovery calls reused the search and returned the same six run IDs. |
| DPLEvolve | Built a public-source core and verified 89 native algorithm files. A live Teacher assigned one Student, reviewed the measured proposal, and the native selection accepted source commit `e60cc1d`. The placement hash matched the CTS and routing inputs. The SDK resolved all three fact views for `run-c4b75d301f604ac6b6687629b124b30c`, which had zero route DRC and retained its ID on recovery. A separate saved-patch replay delivered `run-f27a93761df344febbb195b93c8d33e9`. |
| GoalEvolve | Compiled the public source through EF and passed all four official structural checks on GCD. After the first budget expired, the native CLI reused the Teacher plan and four Student sessions. All four candidates completed physical evaluation. The native verdicts refuted their hypotheses, and the original parent was retained. Platform recovery reused the completed round. The selected baseline and all four candidates were remeasured with their own EF producers. The retained baseline delivered three fact views, zero route DRC, and the same ID on a second recovery, `run-7865578b0df74cbbb0bfe5c73b1305d2`. |
| TimingECOAgent | Ran a two-round native session at 400 ps with four cores and recovered the same delivery ID. Common physical validation rerouted the selected checkpoint to zero DRC. In a separate EF-supervised action check, inserting a `BUF_X2` connected the selected load through it, and removing the buffer restored the original topology. |

The GCD runs cover the platform handoffs and the specialist paths listed above.
Paper-scale search and statistical results have separate protocols and
records. [Earlier local GCD acceptance](../../../archive/records/A111_GCD_SPECIALIST_ACCEPTANCE_20261120.md)

## Handoff review follow-up

Specialist dispatch checks the EF-registered identity of the actual files or
artifact IDs it supplies. Unfinished recovery verifies the requested runtime
and qualified environment. Goal resolves copied checkpoints from native
Student and stage baseline receipts and rejects ambiguous producers. Controller
snapshots preserve working-tree deletions and renames. Native ORFS Make paths
are checked before dispatch.

A fresh GitHub checkout of `ba80e93` with the follow-up patch rebuilt 11 wheels
and installed ten Python environments. `python3 dev.py all check` passed
2,569 tests with one host-dependent skip. OSV returned no matches for the 66
release dependency pins after the Black and setuptools updates.

An isolated GCD/Nangate45 run at 400 ps delivered an ORFS baseline, a cited
Query diagnosis, and one native Timing ECO round. The first Query attempt
timed out at 240 seconds. A narrower prompt succeeded on retry. The delivered
result `run-092d8d817a474678b988d99149f1f0db` had zero route DRC, resolved
all three fact views through the SDK, and kept its ID on recovery. The SDK
downloaded the three ECO input artifacts and their hashes matched the handoff
receipt. Separate checks using the live EF records rejected changed Goal and
Flow input files, a changed DPL archive, a changed ECO artifact receipt, and a
replaced image for unfinished recovery. Flow, DPL and Goal full-search
acceptance is recorded in the specialist table above.

For the ARM64 build history, the initial Bazel run failed a Slang archive
checksum. The CMake build used the same pinned Slang Git commit. The next
GCD run reached GDS and showed that the compiled KLayout executable was
outside PATH. The final run reused the saved native build and verified the
packaged runtime. [Initial build](https://github.com/CODA-Team/ChipEvolve/actions/runs/44697993963) · [GDS failure log](https://github.com/CODA-Team/ChipEvolve/actions/runs/44730556430)

## Release cleanup slices

The owner accepted Slice 1 on 2026-11-28. It rejects missing, non-numeric and
non-finite final metrics and makes result comparison depend on adoption rules
in one direction. Its root check passed 1,147 tests.

Slice 2 moves fact publication, source preparation, physical continuation and
business recovery to their [declared layers](../../../ARCHITECTURE.md#root-package-layers).
The complete 42-module root graph has zero cyclic import groups and zero upward
layer imports. Both counts include function-local imports. Four lower-level or
orchestration owners were added to the previous 38 modules. The root CLI and all
13 subcommand help outputs match the Slice 1 baseline.

`python3 dev.py root check` now includes root code formatting alongside lint,
dependency consistency and pytest. It passed 1,151 tests after the Slice 2
changes. The existing regression assertions were retained while test bindings
followed the relocated functions. The [admin file catalog](../../../admin/FILE_CATALOG.csv)
identifies 12 public install/runtime files, two guide files, 98 root test files,
50 test-support files and 394 historical files, with consumers and proposed
destinations.

The owner accepted Slice 2 and the isolated Slice 3 installation/EDA checks.
Slice 3.5 is paused after default configuration fixes and test/support migration;
root package migration and historical archiving remain unfinished. Slice 4A's
path repairs passed 1,168 root tests and have been accepted by the owner.

Slice 4B implements the approved business types, strict loading boundaries,
CLI-independent requests and common specialist Protocol. Its engineering receipts
are under `var/release/slice4b-20261128/`; the owner has accepted and closed
Slice 4B. Its four new modules brought the root graph to 46 implementation modules.
Type diagnostics, zero-submission negative cases, wire/SHA compatibility,
architecture checks and the complete root regression are separate gates. A new
isolated GCD instance checks the changed runtime seams using the already
qualified image and pinned module installations.

The local Query and Data Foundation checkouts retain their previously reported
pin differences and user changes. Slice 4B does not change their source or the
source manifest.

Slice 4C implements the approved responsibility and public-boundary cleanup.
`goal.py`, `eco.py` and `flow_delivery.py` bring the root graph to 49 modules;
`native.py` retains six explicit public aliases. Code evidence has three typed
public interfaces, and the three orchestration entry points expose their input,
execution and delivery stages. Whole-package AST gates cover private access,
cyclic imports, upward imports and CLI isolation. The root check passes 1,310
tests. Pyright checks five strict contract/caller files and an 18-file basic
call chain with zero errors; seven intentional protocol errors are diagnosed.

The short real ECO check uses an independent copy of the stopped Slice 4B
EF/DF state and the original immutable baseline/context. It does not start the
old services or repeat the search. Its result is a no-op, with no claimed PPA
gain. Three archived A111 Flow configurations match their recorded SHA256,
but this alone does not qualify the new collector. Complete Code evolution
packages and Flow success/failure collector runtime acceptance remain pending
where the historical materials are unavailable or not qualified. The complete
gate status and limitations are in
`var/release/slice4c-20261128/SLICE4C_REPORT.md`.

The owner has accepted and closed Slice 4C, including the documented limits of
its G6 evidence. Slice 4D is approved for implementation, with the initial Git
synchronization audit and confirmed backfill preceding source work. TUI and Web
remain frozen. Engineering, business acceptance and remote delivery are tracked
separately in the [release scope](../../../docs/release/2026-11-28/ACCEPTANCE.md).


## Slice 4D implementation (pending business acceptance)

First synchronization delivered `e99c33b` and `4c8bccd` to the authorized
engineering branch. The original user workspace and module modifications remain
untouched. Slice 4D works from that clean delivery with the same nine public pins.

Steps 1–2 add the integration profile and named resource/admission owners.
Steps 3–4 move 51 implementations into four packages with one-object legacy
compatibility, and archive 377 files with their original SHA256. Seventeen
unaccepted local files stay at their original paths outside the delivery.
The recursive physical graph, original logical layers, private boundaries and
CLI/driver compatibility are checked. Static/root checks, zero-edit GCD runtime
checks and final Git delivery have separate receipts; none implies owner acceptance.

The isolated default GCD closure, Flow switch separation and final delivery are
tracked in the Slice 4D report. Complete real Code additional delivery, Flow
collector and some historical Goal recovery evidence remain inherited gaps.
No new long Code build or model search is authorized here. TUI/Web remain frozen
until the owner accepts the backend prerequisites.


Slice 4D engineering evidence: [report](../../../docs/release/2026-11-29/SLICE4D_REPORT.md).
The root gate passed 1,347 tests; default GCD proof, replay, adoption and
completed recovery passed. Owner business acceptance and Git delivery remain
separate; TUI/Web remain frozen.

## P0 measurement and adoption checks (pending business acceptance)

Measured results now have to agree with the frozen objective and with one
another on the conditions they report. Validation checks both the candidate
and its independent replay for constraint violations. Adoption verifies the
netlist and Liberty inputs, proof receipt, replay Run and saved SDK measurements
before updating the design. Finite over-limit results remain available for
diagnosis.

The root gate passed 1,419 tests. The recorded GCD baseline and its independent
replay pass the new checks. The historical receipt review, negative cases and
evidence limits are documented in the
[P0 engineering receipt](../../../docs/release/2026-12-03/P0_EVIDENCE.md).

## Local queue and tutorial (pending business acceptance)

Execution Foundation uses one effective CPU and memory budget for submission,
claim and queue reporting. An explicit request is checked against that budget.
The 6 GiB default still applies when the task omits memory. The local stack can
set the worker limit at initialization. Fresh root tasks omit the old
`memory_approval` label and saved tasks retain their recorded inputs.

A clean isolated checkout built 11 wheels and ten environments on a single
Linux host. The 4-core, 8 GiB GCD instance ran with two worker slots.
The [walkthrough](../../../docs/tutorial.md) resolved all three fact views through the
SDK. Independent replay and adoption passed, and completed recovery returned
`run-ea2a2d878f3349dba450731f60cd245e`. The baseline and replay both had zero
route DRC. The logic proof ran with an explicit 8 GiB reservation. The same
instance also confirmed all four specialist input bindings and rejected an
unregistered Goal ODB. This check covered the bindings and the tutorial flow.

## Live capacity and Flow recovery (pending business acceptance)

The launcher, SDK and tutorial now read the effective instance budget from
`/kernel/health`. The endpoint works before the first run. The local stack
checks the reported execution directory and budget. A fresh installation
confirmed the same 4-core, 8 GiB budget before submission and while a real
ORFS task held a reservation. An incorrect execution directory was rejected.
The GCD baseline and independent replay both had zero route DRC. Restarting
the stack preserved the original result ID and all three SDK fact views.

The current Flow collector delivered six routed candidates from a completed
search and three from a failed search. The archived parent runs and artifacts
were verified against the copied EF registry. Independent measurement and
fact delivery ran under the original design conditions. Both collections
resolved the ORFS and OpenSTA views through the SDK. The second collection
retains the failed search status and marks its candidates as evidence.
Mixed campaign receipts were rejected before artifact transfer in both paths.

The affected gates passed 1,431 root tests and 393 execution tests with six
host-dependent skips. Pyright reported zero errors in the 7-file strict and
20-file core checks. This checkpoint is available locally.

## Code candidate handoffs (pending business acceptance)

Candidate export uses the frozen DPL or Goal controller and its recorded Python
environment. Completed recovery verifies the candidate inventory against the
saved result and selected run. Missing evidence, changed controller files and
manifests from a different run are rejected.

The pinned local installation passed 3,208 tests with six host-dependent skips.
Four archived GoalEvolve Student checkpoints matched their EF registrations.
Common OpenROAD measurement produced zero route DRC for each. Both fact views
were readable through the SDK, and restarting the stack preserved each Run ID.
The current DPL collector recovered the registered winner and kept its Run ID
without a new EF task. An isolated replay used the same campaign's archived
control as its comparison reference and delivered the registered Student as
an additional candidate. CTS and routing used the candidate's recorded
placement hash. Route DRC was zero, the SDK resolved both fact views, and
recovery after restart preserved the run IDs and EF task set. The original
campaign promoted this Student. A current native search that naturally
produces several eligible candidates still needs acceptance.

PyPI returned vulnerability metadata for all 66 release constraints on
December 3, 2026, with no advisories in those records. The CPU PyTorch pin
was checked using the corresponding PyPI base version.

## Specialist CLI admission (pending business acceptance)

DPL framework and prebuilt replay reserve resources for the operations they
execute. Goal replay includes the native build budget because it can compile
OpenROAD in its private evaluation workspace.

On a 4-core, 8 GiB GCD instance, the public CLI ran DPL framework with a
verified prebuilt core and a saved Query context. All three EF baseline jobs
succeeded. Common CTS and routing consumed the selected placement, route DRC
was zero, and the SDK resolved all three fact views. The CLI recovered the
same Run ID. Goal cold replay on that instance was rejected before EF
submission. The root gate passed 1,438 tests, and Pyright reported zero errors
for the resource module.

## Goal public recovery (pending business acceptance)

The public `resume` command recovered the archived GCD campaign from its
native completion receipt. It resolved the retained baseline to its original
physical producer even though the four Student checkpoints had the same
bytes. The common run and all four additional candidates completed with
zero route DRC and readable SDK facts. This recovery submitted 21 shared
measurement and fact tasks. Service restart reused all five result IDs
without creating tasks. The CLI rejected a missing candidate receipt in
the isolated copy and recovered the same result after restoration.

Both Python examples in the ASP-DAC walkthrough ran against the installed
GCD instance. The fact example reads setup worst slack, total power and area
with canonical units through Data Interface.

## Clean installation (pending business acceptance)

A fresh checkout of `f26d234` used the public module checkout script with a
local mirror of the exact pins. It rebuilt 11 wheels, installed ten Python
environments and ran the single-host GCD walkthrough with its authoring
workspace hidden. Baseline, independent replay, adoption, SDK reads and
recovery after restarting the stack passed.

The Query Agent checks now install Node.js 24.19.0 through Pyright's Node.js
extra. The previous installation selected Node.js 10 on a system-only PATH
and failed. With the pinned wheel, Pyright and all 228 Query Agent tests
passed with the same PATH.

## Timing ECO report portability (pending business acceptance)

The ECO launcher gives OpenROAD a private temporary directory inside the
experiment. The matching TimingECOAgent change uses Tcl temporary files for
timing reports and propagates report errors before fanout ranking can turn
them into slack values. Native reports still represent sinks without timing
paths as before.

Using the qualified OpenROAD image and a routed GCD checkpoint, the repaired
launcher produced the same sibling-slack and fanout reports with read-only
`/tmp` as the original tool produced with writable `/tmp`. The path and
fanout probes returned identical values, and the scan left the temporary
directory empty. The root launcher and the TimingECOAgent change were tested
together. The local gate passed 3,214 tests with six host-dependent skips.
Updating the published root pin requires the matching module commit to be
available on its platform branch.

## Local stack ownership (pending business acceptance)

Startup verifies that Data Foundation is serving the instance's writable
snapshot database. An Execution Foundation health response without its
execution state now points the operator to the pinned wheel installation.
Stop checks the task queue at the port from the recorded execution process.

Two isolated stacks with the pinned wheels reproduced the old startup
accepting another catalogue. The current startup rejected it. With a short
task running in the first instance, stop refused a configuration pointing to
the idle second instance. After the task succeeded, the same command stopped
only the first instance. The root gate passed 1,440 tests.

## ASP-DAC walkthrough rerun (pending business acceptance)

A fresh Rocky Linux x86_64 checkout of `c5ef269` resolved all nine pins from
a local Git mirror, rebuilt 11 project wheels and installed ten environments.
It used the fixed dependency wheelhouse and qualified ORFS image. Both Python
blocks in the walkthrough ran as written.

The GCD baseline and its independent replay each had zero route DRC. The
logic proof covered all 18 output bits, the SDK resolved all three fact
views, and selection recorded the adopted baseline. After stopping and
restarting the stack, `resume` returned the original measured Run ID and the
same 13 EF runs. Both services were stopped at the end.

The same checkout passed 3,214 tests with six host-dependent skips. This
walkthrough used its recorded TimingECOAgent pin. The report portability fix
has its own paired validation and awaits module synchronization.

## Specialist operation dispatch (pending business acceptance)

The CLI request and typed specialist adapters use the same supported-operation
table. Flow and Timing ECO reject `run --operation replay` before creating an
experiment. Previously both adapters could take that request and start a new
search. Independent result validation and delivery recovery keep their
existing `validate` and `resume` commands.

Both affected CLI calls were checked using a routed GCD result from the fresh
tutorial installation. They returned an error on the operation field before
either experiment directory was created. The DPL, Goal and ORFS replay paths
retain their operation bindings. The root gate passed 1,442 tests.

## Model CLI preflight (pending business acceptance)

Diagnosis checks for Codex before preparing facts. Dispatch also checks
before opening an experiment when it needs a new diagnosis or a native ECO,
DPL or Goal model search. DPL and Goal replay can reuse a saved context
without the model CLI. Flow can still use its configured launcher.

In a fresh GCD instance prepared for ECO, diagnosis and ECO both returned
the missing CLI error with Codex hidden from PATH. The EF run list was
unchanged. The root gate passed 1,451 tests.
