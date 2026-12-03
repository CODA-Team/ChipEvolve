# Measurement comparison and adoption evidence

Engineering checkpoint for the scientific result boundaries. The review used
the delivered baseline `e731db096ab444ee6de6847559a5189ea9dde92a`.

## Recorded GCD measurements

The [Slice 4D receipt](../2026-11-29/runtime-summary.json) identifies the two
measurements used here. The candidate is `run-5f89ea0356f24fbf9b5b703bc867cdbd`
and the independent measurement is `run-b7d27cb1d35e484fa41b74a2d86cbad1`.
Their original result SHA256 values are
`462c7c6441d26ec2d15b195ab7d65b78c5f5ddeb3f9b64260fb9cd7eb28dc2b0` and
`7bb6cdbc77129841f06df439b4f27b49eeb4304d6c72a9c245cec79b8397c738`.
The CLI read the saved EDA outputs with services stopped. Each adoption probe
had a separate temporary state directory.

| Input to the CLI | At the 4D baseline | With the boundary checks |
|---|---|---|
| Original GCD result and validation | Compared and adopted | Compared and adopted |
| Same condition ID with a conflicting SDC hash, Liberty hash, image hash, power unit or propagated-clock setting (five separate comparisons) | All five produced deltas | All five identify the conflicting field |
| Native common-measurement metadata changes watts to milliwatts, nanoseconds to picoseconds, or micrometres to nanometres | All three produced deltas | Rejected before comparison |
| Finite power above its limit | Returned the measurement and a power violation | Same |
| Proof with an empty input hash map | Wrote a decision and incumbent | Rejected before either write |
| Independent replay attributed to the candidate's own Run | Wrote a decision and incumbent | Rejected before either write |

The 114 original experiment and adoption JSON files had identical hashes before
and after the probes. The check reuses the existing measurements and makes no
new claim about optimization gain.

The stopped EF instance recorded 13 successful tasks. Its physical baseline
and replay used the SIF with SHA256
`8e6ee7aac233da078364649fa8111dac5de33a3589f5445dcffd96f9d6d8dd39`.
Both common-measurement commands invoked the image's OpenROAD. Joining
that image and binary digest to the qualified build identifies ORFS
`5105b0a77`, OpenROAD `27288f5c90` and OpenSTA `e983e15b2`.
The Yosys proof log reports `0.68+post`. A specialist's rebuilt or
modified executable has its own identity and requires its own run receipt.
[Common toolchain provenance](../../../archive/records/COMMON_TOOLCHAIN_AUDIT_20261012.md)

## Historical evidence

An offline review examined 166 distinct measurement Runs. Where archived
absolute paths had moved, the review mapped file reads to the preserved source
bytes. It kept the original receipt paths, identities and hashes for all
comparisons. The normal CLI still requires readable input paths.

Using the literal paths on the audit machine, the product could load 16 of the
166 results and verify 5 of the 29 previously passed receipts.

Frozen evaluation conditions agreed across the 166 receipts. One diagnostic
result had no route DRC measurement and failed the typed loader. Of 29
previously passed validation receipts, 23 met the current adoption checks,
five used the previously disqualified EQY SAT strategy, and one lacked four
proof inputs. Five additional validation records represented failed or
intermediate work. The row-by-row source and paper review is retained with the
local evidence.

For 22 of the 23 qualifying validations the saved SDK responses or detached
SDK receipt supplied all seven measured values. The earliest SDK response
exposed five. For that response the verifier also requires the original
exported measurement JSON, tied to the SDK evidence by its producer and SHA256,
and checks all seven values there.

## Reproducing the software checks

From the pinned checkout with the documented environments installed, run
`python3 dev.py root check`. The observation regressions exercise result loading,
comparison and specialist preflight. The adoption regressions check both
netlists, Liberty inputs, replay identity and publication side effects.

The four Pyright projects live in
[`docs/release/2026-11-28/checks/`](../2026-11-28/checks/).
Run `agent/query-agent/.venv/bin/pyright --project` with each JSON file.
The strict and core projects must pass. The two negative projects intentionally
produce seven protocol diagnostics and four resource diagnostics respectively.

| Engineering check | Observed result |
|---|---|
| `python3 dev.py root check` | Dependency, Ruff lint and format checks passed. All 1,419 tests passed in 33.23 s. |
| Targeted result, dispatch, validation and adoption regression tests | 530 passed. A candidate with three DRC violations fails validation even when the replay has zero violations and identical PPA. |
| Pyright | Strict (7 files) and core (20 files) reported zero errors. Negative cases matched all seven protocol and four resource diagnostics by file, location and rule. |
| Static architecture | 59 physical Python files and 51 implementation modules. Both graphs are acyclic. The layer and private-access checks found zero violations. |

The recorded GCD check exercised the CLI offline. The separate software
regressions cover conflicting SDK values, invalid violation counts, reuse of
either input Run as the replay, and replacement of an objective before the
adoption decision is written. Business acceptance is pending.
