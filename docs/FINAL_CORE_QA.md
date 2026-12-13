# Final engineering QA and core freeze review

Final verdict: **ready for a reviewed core checkpoint and controlled independent evaluation**
within the documented domain/operator/budget limits. This is not production integration,
complete equivalence, independent defect-detection accuracy or an automatically committed freeze.
All confirmed P0/P1 issues found in this audit are corrected; no P0 was identified. Sixteen
P1 finding groups and one small P2 preflight issue are documented below.

Branch: luzain/core-verification. Starting committed checkpoint:
`0afffcbbdb97e08ded98b67eb2dae558c31264f5`. Corrections remain uncommitted.
Dataset: `df13c3568b8d4aa5e105557a54b7d99154f57f69`.
Sandbox: `41b831cd691041044ad442172ccb74afc21c4d6c`, unchanged detached checkout.

## Scope and validation ownership

Three parallel agents owned intelligence/semantics, verification/adapters, and mutation/gaps.
The main agent owned orchestration, review, repair/harness, integration and combined validation.
Edits were isolated by file ownership; the final implementation was fingerprinted and remained
unchanged throughout the final real replay.

Audited modules: contracts, adapters, intelligence, semantics, verification, mutation, gaps,
orchestration, integration, review, deterministic doubles, foundation/dataset preparation,
standalone harness and PowerShell wrappers. Public schema definitions and sandbox source were
inspected for compatibility but not changed. Production DB/routes/scheduling/frontend were not
modified. Reference Python and independent evaluation assets were not inspected.

## Confirmed defects, reproductions and corrections

All new regressions were observed failing before their corresponding fixes where applicable;
existing tests were retained without weakened assertions. Run the focused regressions with:

```powershell
.\.integration\venv311\Scripts\python.exe -m pytest -q backend/tests/pipeline/test_qa_intelligence.py backend/tests/pipeline/test_qa_verification.py backend/tests/pipeline/test_qa_mutation_gaps.py backend/tests/pipeline/test_qa_orchestration.py
```

| ID / severity | Reproduction / former behavior | Root cause and correction | Regression file |
|---|---|---|---|
| F01 P1 | Reverse/write/escape a split list, or overwrite a field through loop/function/exception binding; old field roles survived | Incomplete alias/binding invalidation. Remove positional roles and dependent aliases conservatively | test_qa_intelligence.py |
| F02 P1 | Shadow input/Decimal/sys or rebind/decorate a parsing helper; old mapping treated it as trusted | Identifier spelling was trusted. Require unshadowed primitives/imports and verified transparent helpers | test_qa_intelligence.py |
| F03 P1 | Model returns a whitespace-only rule ID; old modernization accepted it | Length-only ID validation. Reject blank generated IDs with sanitized source_mapping failure | test_qa_intelligence.py |
| F04 P1 | response.text accessor raises RuntimeError carrying a synthetic secret; old gateway propagated it | Too-narrow exception handling around response access. Sanitize validation/access exceptions, preserve BudgetExceeded, do not retry malformed output | test_qa_intelligence.py |
| F05 P2 | Duplicate hint IDs consumed a simulated provider call before rejection | Missing context preflight. Reject nonblank/duplicate hint IDs before generation | test_qa_intelligence.py |
| F06 P1 | Executor mutates source/stdin/files/output-files/IDs and returns matching metadata; old execute_checked accepted it | Validation used the mutated request. Deep-snapshot dispatch and reject mutation | test_qa_verification.py |
| F07 P1 | Shared exact policy changes to normalization during execution; old verifier could report a match | Mutable policy reference. Snapshot at verify/report reconstruction entry | test_qa_verification.py |
| F08 P1 | Frozen LoanRecord.model_copy introduces invalid ID, float money or out-of-domain values; old wire emitted them | Pydantic model_copy bypasses validators. Revalidate at serialization | test_qa_verification.py |
| F09 P1 | Extract days then transform/overwrite it; old boundary fallback restored the days role by name | Compatibility aliases overrode invalidated provenance. Permit aliases only for narrow fixtures without protocol extraction | test_qa_mutation_gaps.py |
| F10 P1 | A Decimal('-0.00') financial threshold omitted the valid zero witness | Signed generated zero failed the conservative record validator. Canonicalize generated zero unsigned; do not accept signed input records | test_qa_mutation_gaps.py |
| F11 P1 | Shadow len with a function/import/parameter; old mutation filter claimed an invariant | Built-in len assumption lacked binding checks. Refuse invariant inference for shadowed symbols | test_qa_mutation_gaps.py |
| F12 P1 | Automatically unverified anchors still authorized rule targeting; later successful refinement retained stale uncertainty | Confidence was diagnostic only. mapping_usable gates association/generation; renewed analysis replaces prior automatic assessment | test_qa_mutation_gaps.py; test_qa_orchestration.py |
| F13 P1 | Edit a stored test input while an executor runs; old final publication overwrote the edit | Checkpoint guard covered only sources. Guard the complete expected suite hash and raise PipelineConflict without overwriting the edit | test_qa_orchestration.py |
| F14 P1 | Change an accepted generated input while retaining its ID, or claim an absent/unsupported target kill; old review stayed ready | ID-only cross-check. Bind full TestCase/origin and distinguishability claims to final suite/mutation evidence | test_qa_orchestration.py |
| F15 P1 | Repair threshold70 to0 fixes some cases but regresses prior matches; old harness retained it | No acceptance/rollback policy. Reject regressing/incomplete trials, retain trial artifacts, restore prior candidate, suite and evidence | test_qa_orchestration.py |
| F16 P1 | Same-mutant replay validation raises after successful processing; old CLI still exited0 | Exception handler retained successful status. Set failed and return nonzero | test_qa_orchestration.py |
| F17 P1 | Choose output nested inside preserved evidence; old CLI wrote there | Parent-only artifact constraint. Reject historical evidence descendants before creating output | test_qa_orchestration.py |

The F17 fail-before reproduction briefly created two new probe files in a new child directory.
Only those new files and the empty directory were removed. All159 original files were then
verified unchanged; the permanent regression uses a synthetic temporary directory. No
historical artifact file was overwritten or deleted.

## Final automated gates

| Gate | Result |
|---|---|
| Complete core suite, Python3.11.18 | **316 passed, 0 failed/errors/skipped**, 15.00s |
| Equivalent clean checkout | **316 passed, 0 failed/errors/skipped**, 14.81s |
| New QA regressions | 48: intelligence16, verification13, mutation/gaps11, orchestration/harness8 |
| Existing baseline | All268 test identities retained |
| Compilation and module imports | Passed |
| pip check / PowerShell parser / whitespace checks | Passed |
| Authoritative public schema compatibility | Passed via pinned preparation and regression checks |
| Frozen contracts.py and signatures | Unchanged |
| Credentials | .env ignored and untracked; contents never read |
| Historical artifact protection | All159 live files and317 strengthening files unchanged |

The clean test used a local sparse detached checkout at the starting checkpoint with the
current owned implementation/tests overlaid. No bootstrap schema copies or ignored datasets
were copied. Documented prepare_foundation and prepare_dataset commands materialized only
their allowlisted pinned dependencies. The first QA snapshot omitted tracked pytest.ini;
that setup omission caused one portability-test failure. Including the real tracked config
produced the complete316-pass result; no implementation test was weakened to fix that setup.

Gate evidence: `.integration/final-qa/20261213-core-freeze/` contains core.xml, fresh-core.xml,
fresh-core.log, fresh-checkout.json, environment metadata, protected-artifact hashes and audit.
This is an equivalent working-tree reproducibility check, not a claim that uncommitted code
already exists in a Git commit.

## Distinct evidence categories

| Evidence | Location / meaning |
|---|---|
| Original live Gemini modernization | .integration/phase8c/20261213T044039879544Z-live; genuine model output and real initial/mutation executions; no accepted strengthening tests |
| Historical real strengthening replay | .integration/phase8c/20261213T050215708265Z-replay; zero new Gemini calls; identical-set0/6 to4/6 |
| Final QA mock pipeline | .integration/phase8c/20261213T053211090433Z-mock; all conditional orchestration stages exercised;13 matches;3/6 killed; explicitly mock |
| Focused real Docker QA | final-qa/20261213-core-freeze/focused-docker; eight logical checks passed |
| Final real QA replay | .integration/phase8c/20261213T053000241535Z-replay; results below |
| Independent evaluation | Not performed; instructions prepared for the independent owner |

The mock pipeline reserved one simulated call/16000 tokens and240 simulated executions, but
made **zero actual provider attempts**. Its measurements/results are not real runtime evidence.
Mutation score is not independent defect-detection accuracy.

## Focused real Docker QA

Eight checks passed in23.391s: three normal-domain differential cases covering six records
(multi-record/zero balances and rates/day boundaries; half-cent rounding; conservative maximum),
two separately labeled manual cases for END-only and rejected inputs, and three expected
failure classifications (runtime_error, compile_error, timeout). Thirteen case executions plus
two trusted readiness probes were performed. No Gemini call was made and no resources remained.

Actual COBOL rounding observations: 0.01 at50% gives0.01 interest/0.02 total;1.01 at50% gives
0.51 interest/1.52 total. Balance499999749.99 at100% with9999 days gives999999999.98 total.
The retained candidate agreed. These selected probes are not exhaustive domain validation.
Negative-input rejection and END-only observations do not widen normal-domain generation.

## Final retained-candidate replay

Initial verification: **10 matched, 0 mismatched, 0 errored**.
Accepted strengthening cases: **4**. Final verification: **14 matched, 0 mismatched, 0 errored**.
Same candidate and identical six mutant source hashes: **0/6 killed →4/6 killed (66.67%)**.
Invalid mutants0; mutation timeouts0. Historical16.67% used a different set and is not the
baseline for this comparison. New outcomes were measured rather than forced to match history.

| Mutant | Expression | Rule(s) | Before → after |
|---|---|---|---|
| M-871d797a2d1638f9 | bal_dec<0 → <=0 | R-002 | survived → killed |
| M-59127232844c8d55 | bal_dec>0 → >=0 | R-003/R-004 | survived → killed |
| M-34020a6b19996d68 | rate_dec<0 → <=0 | R-002 | survived → killed |
| M-51cef6897137c315 | days_dec>30 → >=30 | R-004 | survived → killed |
| M-30324195f3297a4a | rate_dec>100 → >=100 | R-002 | survived → survived |
| M-7d233665b4b261da | days_dec<0 → <=0 | R-002 | survived → survived |

Budget consumption: API0/0, token reservations0/0, case executions253/360, mutants6/6,
proposals12/12, repairs0/0. Actual provider attempts0; no usage metadata exists because no
provider request occurred. Measured total272.485s; pipeline265.047s; configured wall budget900s.
Configured case timeout5s. Do not equate those budgets with measured latency or a hard global
process kill deadline; sandbox queue/cleanup may extend a deadline.

Execution accounting:20 baseline +60 mutant baseline +33 proposal witness +28 gap internal
recheck +28 coordinator reverify +84 identical-mutant rescore =253, plus2 readiness probes.
There are255 raw Docker records. Scores and killing IDs were independently reconstructed from
those records; all255 results were ok, exit0 and untruncated. Four accepted witness agreements
and actual target differences were rechecked. Both before/after inventories and new-leftover
comparisons contain containers=[] and tempdirs=[]. Human approval remains null.

## Fingerprints and integrity

| Binding | SHA-256 |
|---|---|
| Candidate, unchanged | 32d10b548efb5a99230bcee0c80197679599080366e4b8903d636bc9b12c3b00 |
| Original COBOL | b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013 |
| Initial suite | a2e7ab070568491c10fbe7aa3a9300dfd6a21636f521687e38b6438e4df55457 |
| Final suite | 19d929207d1dfb714fe8bf35e4c562460e19e6dc0f229588bebbd88297a5aabf |
| Implementation fingerprint | ff6c1f328883d49cb28bc9aedbd8d4988b31658392aa14cd4d11a6d908e28a3e |

Implementation fingerprint is SHA256 of compact sorted JSON mapping owned runtime/tool/
dependency/config paths to their exact local file SHA256 values; details are in
final-qa/20261213-core-freeze/implementation-fingerprint.json. It is not a future commit SHA.
The replay has artifact-sha256.json and final-qa-audit.json. Final store/public evidence/review
agree; candidate, source, suite and mutant bindings validate. This is reproducible local
evidence, not cryptographic attestation of an execution environment.

## Remaining limits and handoffs

The proposal budget leaves rate=100 and days=0 mutants actionable and surviving, not
equivalent. Arithmetic/rounding mutation operators are limited. AST mapping is conservative
structural analysis, not a general solver or proof of COBOL semantics. Manual fixture anchors
are separate from automatically established mappings; rejected automatic hints cannot authorize
semantic targeting. Generation varies one field in seed contexts and is not a general solver
for compound prerequisites.

Normal-domain limits remain ASCII IDs1..10, balance<=499999749.99, rate0..100, integer
days0..9999, at most two decimal places, explicit END. Full Member2 business-domain compatibility,
EOF/truncation/excess-precision/overflow behavior and complete equivalence are not claimed.
Host Python3.11.18 and container Python3.12.16 are distinct runtime claims.

Rachana still owns production adapters, transaction/worker claims, startup/HTTP trigger wiring,
combined backend testing and sandbox corrections. Core guards are not distributed atomic CAS.
Exact reproduction of the lifecycle boundary: edit a source/candidate/suite while a job runs;
core raises PipelineConflict without stale publication, and the job owner must reconcile its
claim/status. Do not overwrite a newer edit to force a status. Ubuntu Linux-home writable-mount
permissions (UID1000 directories versus UID10001 container) and writable-space growth limits
remain infrastructure-owned. Windows validation does not establish native Linux-host readiness.

The complete copy-ready integration contract is [CORE_FREEZE_HANDOFF.md](CORE_FREEZE_HANDOFF.md).
Independent owner instructions are [INDEPENDENT_EVALUATION.md](INDEPENDENT_EVALUATION.md).
Freeze the reviewed commit before independent testing, keep evaluation assets out of prompts,
and report actual mismatches/errors separately. No independent evaluation was performed here.

No credentials, virtual environments, bootstrap schema copies or ignored raw artifacts belong
in the checkpoint. Nothing has been merged, staged, committed or pushed automatically.

## Exact accepted records and complete output witnesses

These are actual final-QA outputs. Each input record is followed by exactly `\nEND\n`.
Every listed result has Docker provenance, status ok, exit0 and truncated=false.

| Generated ID | Exact record | Target |
|---|---|---|
| G-adb42d1b43efadd6 | `L001\|0.00\|5.00\|10` | M-871d797a2d1638f9 |
| G-0da83e307970480f | `L003\|0.00\|4.50\|40` | M-59127232844c8d55 |
| G-474fe038b8ae0c17 | `L001\|10000.00\|0.00\|10` | M-34020a6b19996d68 |
| G-a29b89e65820b80d | `L001\|10000.00\|5.00\|30` | M-51cef6897137c315 |

### G-adb42d1b43efadd6

Complete stdin:

```text
L001|0.00|5.00|10
END
```

COBOL and candidate stdout (identical, including trailing LF):

```text
ENTER RECORD: ID|BALANCE|RATE|DAYS
RESULT|L001|SUCCESS|0.00|0.00|0.00
ENTER RECORD: ID|BALANCE|RATE|DAYS
BATCH_COMPLETE
RECORDS_PROCESSED|0001
```

Target M-871d797a2d1638f9 stdout:

```text
ENTER RECORD: ID|BALANCE|RATE|DAYS
RESULT|L001|REJECTED|0.00|0.00|0.00
ENTER RECORD: ID|BALANCE|RATE|DAYS
BATCH_COMPLETE
RECORDS_PROCESSED|0001
```

COBOL: stderr="", output_files={}, duration_ms=1110.

candidate: stderr="", output_files={}, duration_ms=1125.

M-871d797a2d1638f9: stderr="", output_files={}, duration_ms=985.

### G-0da83e307970480f

Complete stdin:

```text
L003|0.00|4.50|40
END
```

COBOL and candidate stdout (identical, including trailing LF):

```text
ENTER RECORD: ID|BALANCE|RATE|DAYS
RESULT|L003|SUCCESS|0.00|0.00|0.00
ENTER RECORD: ID|BALANCE|RATE|DAYS
BATCH_COMPLETE
RECORDS_PROCESSED|0001
```

Target M-59127232844c8d55 stdout:

```text
ENTER RECORD: ID|BALANCE|RATE|DAYS
RESULT|L003|SUCCESS|0.00|500.00|500.00
ENTER RECORD: ID|BALANCE|RATE|DAYS
BATCH_COMPLETE
RECORDS_PROCESSED|0001
```

COBOL: stderr="", output_files={}, duration_ms=1187.

candidate: stderr="", output_files={}, duration_ms=1187.

M-59127232844c8d55: stderr="", output_files={}, duration_ms=1219.

### G-474fe038b8ae0c17

Complete stdin:

```text
L001|10000.00|0.00|10
END
```

COBOL and candidate stdout (identical, including trailing LF):

```text
ENTER RECORD: ID|BALANCE|RATE|DAYS
RESULT|L001|SUCCESS|0.00|0.00|10000.00
ENTER RECORD: ID|BALANCE|RATE|DAYS
BATCH_COMPLETE
RECORDS_PROCESSED|0001
```

Target M-34020a6b19996d68 stdout:

```text
ENTER RECORD: ID|BALANCE|RATE|DAYS
RESULT|L001|REJECTED|0.00|0.00|0.00
ENTER RECORD: ID|BALANCE|RATE|DAYS
BATCH_COMPLETE
RECORDS_PROCESSED|0001
```

COBOL: stderr="", output_files={}, duration_ms=1172.

candidate: stderr="", output_files={}, duration_ms=1014.

M-34020a6b19996d68: stderr="", output_files={}, duration_ms=968.

### G-a29b89e65820b80d

Complete stdin:

```text
L001|10000.00|5.00|30
END
```

COBOL and candidate stdout (identical, including trailing LF):

```text
ENTER RECORD: ID|BALANCE|RATE|DAYS
RESULT|L001|SUCCESS|500.00|0.00|10500.00
ENTER RECORD: ID|BALANCE|RATE|DAYS
BATCH_COMPLETE
RECORDS_PROCESSED|0001
```

Target M-51cef6897137c315 stdout:

```text
ENTER RECORD: ID|BALANCE|RATE|DAYS
RESULT|L001|SUCCESS|500.00|500.00|11000.00
ENTER RECORD: ID|BALANCE|RATE|DAYS
BATCH_COMPLETE
RECORDS_PROCESSED|0001
```

COBOL: stderr="", output_files={}, duration_ms=1093.

candidate: stderr="", output_files={}, duration_ms=937.

M-51cef6897137c315: stderr="", output_files={}, duration_ms=906.

## Complete pending checkpoint file list

This list includes the uncommitted Phase8C foundation plus final QA, relative to the starting checkpoint.

- `backend/app/pipeline/adapters.py`
- `backend/app/pipeline/gaps.py`
- `backend/app/pipeline/intelligence.py`
- `backend/app/pipeline/mutation.py`
- `backend/app/pipeline/orchestration.py`
- `backend/app/pipeline/review.py`
- `backend/app/pipeline/verification.py`
- `docs/CORE_IMPLEMENTATION.md`
- `docs/PHASE_6_7_FOUNDATION.md`
- `docs/PIPELINE_INTEGRATION.md`
- `backend/app/pipeline/semantics.py`
- `backend/tests/pipeline/test_gap_provenance.py`
- `backend/tests/pipeline/test_mutation_priority.py`
- `backend/tests/pipeline/test_qa_intelligence.py`
- `backend/tests/pipeline/test_qa_mutation_gaps.py`
- `backend/tests/pipeline/test_qa_orchestration.py`
- `backend/tests/pipeline/test_qa_verification.py`
- `backend/tests/pipeline/test_semantics.py`
- `backend/tests/pipeline/test_standalone_validation.py`
- `docs/CORE_FREEZE_HANDOFF.md`
- `docs/FINAL_CORE_QA.md`
- `docs/INDEPENDENT_EVALUATION.md`
- `docs/PHASE_8C_CORRECTION_VALIDATION.md`
- `docs/PHASE_8C_STANDALONE_VALIDATION.md`
- `tools/requirements-validation.txt`
- `tools/validate_core.ps1`
- `tools/validate_core.py`

Excluded pre-existing authoritative development bootstrap copies: backend/app/__init__.py, backend/app/schemas.py, backend/app/reports.py. They remain untracked and are supplied by the pinned preparer for local tests.

## Exact manual Git checkpoint commands

Run from the repository root after reviewing the changes. No command below has been executed by the agent.

```powershell
if ((git branch --show-current) -ne 'luzain/core-verification') { throw 'Wrong checkpoint branch' }
$coreFiles = @(
    'backend/app/pipeline/adapters.py',
    'backend/app/pipeline/gaps.py',
    'backend/app/pipeline/intelligence.py',
    'backend/app/pipeline/mutation.py',
    'backend/app/pipeline/orchestration.py',
    'backend/app/pipeline/review.py',
    'backend/app/pipeline/verification.py',
    'docs/CORE_IMPLEMENTATION.md',
    'docs/PHASE_6_7_FOUNDATION.md',
    'docs/PIPELINE_INTEGRATION.md',
    'backend/app/pipeline/semantics.py',
    'backend/tests/pipeline/test_gap_provenance.py',
    'backend/tests/pipeline/test_mutation_priority.py',
    'backend/tests/pipeline/test_qa_intelligence.py',
    'backend/tests/pipeline/test_qa_mutation_gaps.py',
    'backend/tests/pipeline/test_qa_orchestration.py',
    'backend/tests/pipeline/test_qa_verification.py',
    'backend/tests/pipeline/test_semantics.py',
    'backend/tests/pipeline/test_standalone_validation.py',
    'docs/CORE_FREEZE_HANDOFF.md',
    'docs/FINAL_CORE_QA.md',
    'docs/INDEPENDENT_EVALUATION.md',
    'docs/PHASE_8C_CORRECTION_VALIDATION.md',
    'docs/PHASE_8C_STANDALONE_VALIDATION.md',
    'tools/requirements-validation.txt',
    'tools/validate_core.ps1',
    'tools/validate_core.py'
)
git add -- $coreFiles
git diff --cached --check
git diff --cached --name-only
git diff --cached --stat
# Confirm .env, bootstrap schemas, .integration and environments are absent.
git commit -m "fix(core): harden evidence boundaries and freeze validated pipeline"
git push origin luzain/core-verification
```

The actual new commit SHA must be recorded after this deliberate checkpoint; no new commit SHA is fabricated here.
