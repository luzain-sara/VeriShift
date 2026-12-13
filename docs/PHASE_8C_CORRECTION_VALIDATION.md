# Phase 8C correction and real strengthening validation

Historical checkpoint. Final engineering QA and the later replay are recorded in
[FINAL_CORE_QA.md](FINAL_CORE_QA.md).

Core checkpoint before these changes: `0afffcbbdb97e08ded98b67eb2dae558c31264f5`.
Dataset: `df13c3568b8d4aa5e105557a54b7d99154f57f69`.
Infrastructure: `41b831cd691041044ad442172ccb74afc21c4d6c`.
All changes remain uncommitted on Luzain's core branch. No teammate branch was changed.

## Implementation

`backend/app/pipeline/semantics.py` derives field roles from stdin reads, pipe split positions,
indexed/tuple assignments and transparent numeric converters. Conflicting scopes, arbitrary
transforms and destructive assignments invalidate inference and dependent aliases. Conditional
field fallback is recognized only with a compatible length guard. This supports renamed
variables and shifted lines without embedding the audited candidate's line numbers.

`refine_mappings` combines those roles, AST arithmetic/assignments/control flow and rule context.
Recognized operation/control anchors replace inaccurate Python hints. Each result explicitly
states structural AST evidence, not behavioral equivalence. Unsupported shapes retain only
supplied bounds-valid anchors with an **unverified** limitation; they are not presented as new
automatic findings. COBOL anchors remain source-validated metadata, not a parsed COBOL proof.
Manually audited fixture expectations are test assertions, separate from production inference.

Modernization applies refinement after structured/static validation. Existing-candidate
orchestration refines only candidate-bound metadata and persists the result. Unbound/stale
Python mappings remain cleared. The frozen contracts and public schemas were not changed.

`mutation.py` prioritizes mapped numeric business comparisons, then distributes budget across
distinct rule/sites before taking repeated variants or mapped constants. Source-content IDs and
hashes are unchanged. Guard exclusions carry explicit limitations distinguishing a proved
nonempty str.split invariant from equivalence restricted to four-field supported inputs.
Mutable/escaping split lists receive no invented invariant. Malformed-input rejection coverage
is explicitly deferred, not silently claimed equivalent or merged into normal-domain tests.
No arithmetic operator was added merely to improve score; R-005 remains outside the selected
operator set, and unselected rules receive coverage limitations.

`gaps.py` uses AST field provenance before legacy compatibility aliases. Deterministic proposals
use the actual comparison threshold, integer-day or cent-precision neighbors, and prioritize
values where original/mutated predicates differ. It interleaves values within one seed context
and stops varying contexts after a witnessed target, while retaining neighboring checks.
Domain checks, deduplication, explicit END, execution budgets and success-only witnesses remain.
No crash, invalid proposal, timeout or infrastructure failure counts as a semantic kill.

## Exact automatic mappings for the retained candidate

| Rule | Refined Python line anchors |
|---|---|
| R-001 | 24–27, 30–31, 33–35, 37–38, 45–46, 59 |
| R-002 | 41–42 |
| R-003 | 52–53 |
| R-004 | 52, 54–55 |
| R-005 | 57 |
| R-006 | 20, 66, 68–69 |

These values are outputs of AST refinement, not manually assigned replay mappings. Original
and refined metadata are retained separately and bound to the same candidate SHA-256.

## Zero-Gemini replay

The existing standalone harness now has an explicit `-Replay` mode. It validates the Phase 8B
payload, exact retained candidate/source/suite hashes and rule candidate bindings. It creates
a new local Run with the retained candidate and calls PipelineService.reverify_candidate.
It never calls modernization or initializes a Google client. ScriptedGemini has no responses;
API, token and repair budgets are all zero. Isolated Windows Docker is used without batching.

Executed command (repository root, PowerShell):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\validate_core.ps1 -Replay
```

New evidence directory:
`.integration/phase8c/20261213T050215708265Z-replay/`.

Original evidence directory:
`.integration/phase8c/20261213T044039879544Z-live/`.
All **159 original files** were hashed before replay and verified unchanged afterward.

Initial real differential verification: **10 matched / 0 mismatched / 0 errored**.
All six selected mutants initially survived. After deterministic strengthening, the actual
unchanged candidate matched all **14** cases, with zero mismatches/errors. Rescoring the
**identical six mutant sources** killed four, leaving two survivors: **0/6 → 4/6 (66.67%)**.
There were no invalid mutants or mutation timeouts.

The old live run's 16.67% score used a different mutation set and is not a before/after
comparison for this experiment. No claim of strengthening is based on that old score.

## Selected mutant set and observed outcomes

| Mutant ID | Rule(s) | Line | Original → mutated expression | Before → after |
|---|---|---:|---|---|
| M-871d797a2d1638f9 | R-002 | 41 | `bal_dec < 0` → `bal_dec <= 0` | survived → killed |
| M-59127232844c8d55 | R-003, R-004 | 52 | `bal_dec > 0` → `bal_dec >= 0` | survived → killed |
| M-34020a6b19996d68 | R-002 | 41 | `rate_dec < 0` → `rate_dec <= 0` | survived → killed |
| M-51cef6897137c315 | R-004 | 54 | `days_dec > 30` → `days_dec >= 30` | survived → killed |
| M-30324195f3297a4a | R-002 | 41 | `rate_dec > 100` → `rate_dec >= 100` | survived → survived |
| M-7d233665b4b261da | R-002 | 41 | `days_dec < 0` → `days_dec <= 0` | survived → survived |

Four accepted inputs, each followed by exactly `\nEND\n`:

| Generated ID | Record | Target mutant |
|---|---|---|
| G-adb42d1b43efadd6 | `L001\|0.00\|5.00\|10` | M-871d797a2d1638f9 |
| G-0da83e307970480f | `L003\|0.00\|4.50\|40` | M-59127232844c8d55 |
| G-474fe038b8ae0c17 | `L001\|10000.00\|0.00\|10` | M-34020a6b19996d68 |
| G-a29b89e65820b80d | `L001\|10000.00\|5.00\|30` | M-51cef6897137c315 |

## Actual output witnesses

For each accepted case, COBOL, candidate and targeted mutant returned `ok`, exit code 0,
Docker provenance and complete untruncated output. COBOL/candidate stdout agreed exactly;
the target mutant differed. Below are the actual differing RESULT lines; prompts and batch
count lines are retained in the raw witnesses.

| Case | Identical COBOL and candidate RESULT | Target mutant RESULT |
|---|---|---|
| G-adb42d1b43efadd6 | `RESULT\|L001\|SUCCESS\|0.00\|0.00\|0.00` | `RESULT\|L001\|REJECTED\|0.00\|0.00\|0.00` |
| G-0da83e307970480f | `RESULT\|L003\|SUCCESS\|0.00\|0.00\|0.00` | `RESULT\|L003\|SUCCESS\|0.00\|500.00\|500.00` |
| G-474fe038b8ae0c17 | `RESULT\|L001\|SUCCESS\|0.00\|0.00\|10000.00` | `RESULT\|L001\|REJECTED\|0.00\|0.00\|0.00` |
| G-a29b89e65820b80d | `RESULT\|L001\|SUCCESS\|500.00\|0.00\|10500.00` | `RESULT\|L001\|SUCCESS\|500.00\|500.00\|11000.00` |

Raw generation/acceptance evidence: `0150-strengthen.json` contains ten evaluated generated
records/witnesses, four accepted. Twelve proposal reservations cover eleven three-way
evaluations (one input evaluated against two targets) and one duplicate skipped before
execution. The 12-proposal limit was reached while finishing the overdue
target's neighbors; its distinguishing 30-day case had already been accepted. The later rate=100
and days=0 targets remain unexamined by generation in this bounded experiment. They remain
survivors, not equivalent mutants. No budget was increased to force a better score.

## Budgets, measurements and cleanup

| Counter | Consumed / limit |
|---|---:|
| API calls | 0 / 0 |
| Token reservations | 0 / 0 |
| Case executions | 253 / 360 |
| Mutant generation | 6 / 6 |
| Proposal reservations | 12 / 12 |
| Repairs | 0 / 0 |

Configured pipeline wall budget: 900 seconds. Case timeout: 5 seconds including isolated
compilation. Actual measured elapsed: **281.859 seconds**; pipeline measurement: **272.422
seconds**. No provider usage metadata exists because no provider request was attempted;
the summary records zero provider attempts and null token metadata, not a guessed token count.

Execution accounting: 20 baseline + 60 baseline mutant + 33 proposal witness + 28 internal
gap recheck + 28 coordinator reverify + 84 same-mutant rescore = **253 pipeline executions**,
plus **2 trusted readiness probes** = **255 raw Docker execution records**. Every raw record
was checked for successful status, exit 0, untruncated output, source-file hash and Docker mode.

Before and after live pipeline: containers `[]`, sandbox temporary directories `[]`.
New-leftover comparison: both `[]`. Readiness also left no resources. Runtime source remains
the pinned teammate checkout, unchanged. Images match the accepted Phase 8A IDs; Docker
Desktop 29.10.1, desktop-linux, Python container 3.12.16. Core host: Python 3.11.18.
This does not establish native Linux-host validation or resolve the earlier WSL mount issue.

## Integrity and reproducibility

| Binding | SHA-256 |
|---|---|
| Original COBOL | b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013 |
| Unchanged candidate | 32d10b548efb5a99230bcee0c80197679599080366e4b8903d636bc9b12c3b00 |
| Initial suite | a2e7ab070568491c10fbe7aa3a9300dfd6a21636f521687e38b6438e4df55457 |
| Final suite | 19d929207d1dfb714fe8bf35e4c562460e19e6dc0f229588bebbd88297a5aabf |

The public EvidenceReport, VerificationReport, MutationReport, Run, MutationArtifacts and
GapResult were validated. Before/after mutant sources are identical. Killing-test lists were
independently reconstructed from each stage's raw results. Accepted witness agreement and
distinction were rechecked. Final store/evidence/review agree. Human approval remains null;
behavioral_equivalence_proven remains false.

Replay artifacts include original/refined mappings, exact source/candidate/suites, all selected
mutant sources and hashes, baseline/final reports, raw witnesses, execution source files,
budgets, cleanup inventories, implementation hashes and original-artifact protection hashes.
`audit-validation.json` records completed integrity checks. `artifact-sha256.json` lists SHA-256
values for the other 316 replay files; it does not self-hash. This is reproducible local evidence,
not cryptographic attestation of a trusted execution environment.

## Regression and scope

**268 tests passed, zero skipped/failures/errors**, Python 3.11.18, **18.39 seconds**.
The 235 existing test identities remain, plus 33 focused regressions: 13 mapping, 6 mutation
priority, 11 deterministic provenance/boundary and 3 replay/integrity tests. One existing mock
characterization was updated from two to three killed mutants because the corrected generator
now exercises a previously omitted boundary; its exact successful-evidence assertions remain.
Compilation, pip check and whitespace checks passed. Frozen contracts/public schemas were
unchanged; .env remains ignored/untracked and its contents were not read.

Changed core files: semantics.py (new), mutation.py, gaps.py, intelligence.py, orchestration.py.
Validation changes: tools/validate_core.py, tools/validate_core.ps1,
backend/tests/pipeline/test_standalone_validation.py; new test_semantics.py,
test_mutation_priority.py and test_gap_provenance.py. Documentation records this final result;
previous Phase 8C harness/dependency files remain pending in the working tree.

The bounded strengthening innovation is now demonstrated using real execution. This supports
reviewing/checkpointing and freezing the core for controlled independent evaluation, with
the remaining two actionable gaps and operator/domain limits explicitly retained. It is not
complete rule coverage, full equivalence, native Linux validation or production integration.
Reference Python and independent evaluation assets were neither inspected nor modified.
No candidate regeneration, Gemini quota use, sandbox change, schema change, merge, commit or
push occurred. Production wiring and sandbox corrections remain teammate-owned.
