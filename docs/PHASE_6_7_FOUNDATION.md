# Phase 6 coordinator and Phase 7 review foundation

Current combined working-tree validation: **316 passed, zero failures, zero skipped** (final QA; 268 baseline plus 48 regressions),
on Python 3.11.18. Historical checkpoints: 169, then 176 after seven entry-point tests;
Phase 8A adds 31 portability/semantic/batch regressions. See PHASE_8A_COMPLETION.md.
Final real strengthening evidence is in [PHASE_8C_CORRECTION_VALIDATION.md](PHASE_8C_CORRECTION_VALIDATION.md).
The later final-QA replay and freeze gates are in [FINAL_CORE_QA.md](FINAL_CORE_QA.md).

Implemented scope: a callable bounded coordinator, validated review summaries, same-mutant
rescoring, and an explicitly gated live modernization smoke. Startup/HTTP adapters, distributed
job claims, independent held-out evaluation and real Docker validation remain separate.

## Coordinator

```python
from app.pipeline.orchestration import run_pipeline

evidence = run_pipeline(run_id, store=store, gemini=gemini, execute=executor, budget=budget)
```

Use the existing RunStore, GeminiGateway and Executor contracts. No registration occurs on import.
The coordinator snapshots inputs and marks the run running, clears stale reports, modernizes only
when no candidate exists, verifies the baseline, mutates only a matching baseline, strengthens tests,
reverifies the unchanged candidate and rescores the same temporary sources. It publishes strict
version-1 evidence and progress through RunResultsUpdate. The same Budget is used throughout.

An existing candidate, including a human edit, is never replaced with another translation or an
automatic repair. Rule metadata stores the candidate hash; unbound Python mappings are cleared
and reported rather than trusted after edits. Source changes at checkpoints refuse stale writes.
The process-wide nonblocking lock serializes local runs. A production multi-worker RunStore must
provide an atomic durable claim/CAS; checkpoint reads are not a distributed transaction.

Candidate mismatches produce reviewable evidence without mutation scores. Execution errors fail
the run. Budget or component failures preserve available partial evidence with explicit limitations;
no execution mode is invented before an actual result exists. Completed means pipeline processing
finished and human review is required, never behavioral equivalence or approval.

`mutation.retest_mutations` scores existing temporary sources against a new successful baseline.
It consumes execution/time budgets, not a second mutant-generation reservation. This allows the
final mutation report to reflect newly strengthened tests even when generation capacity is exhausted.
Gap proposals rejected for one target may be checked against another; semantic input IDs remain
unique, raw target witnesses are retained, and reference/candidate nondeterminism is rejected.

## Review/export preparation

`review.build_review_report(run)` revalidates the authoritative EvidenceReport, source hashes,
case bindings, a full input-suite fingerprint, raw comparison outcomes, and top-level/nested report consistency. It returns an
internal JSON-ready review summary for the existing backend export/report layer to consume.
It exposes mismatch/error counts, mutation scores, accepted tests, mock provenance, unresolved
limitations and validation issues. It never creates a human approval or claims complete equivalence.
A SHA-256 input-suite binding is stored as a compatible limitation entry in the existing v1
evidence (no public schema extension); it is validated and omitted from human-facing limitations
in the review summary. Legacy evidence without this binding is explicitly flagged for regeneration.
A missing or stale evidence record is not ready for review. Failed partial runs remain explicit.

No public schema, persistence implementation, executor, router or frontend has been duplicated.
Full candidate version storage and generated-test witness persistence still need the production
artifact-store integration; the frozen public EvidenceReport carries hashes and summaries only.

## Development model and credentials

Development model: `gemini-3.5-flash-lite`, selected through `GEMINI_MODEL` only. The
`.env.example` template contains model configuration only; it is currently untracked pending commit. The intelligence engine contains no model ID
and no automatic model fallback/switching. Existing bounded retries, memory caching and shared
API/token/time budgets remain active. Account-wide RPM/TPM/RPD quotas are not inferred from
per-run budgets; the smoke uses only one request. The quotas supplied by the owner are operational
context, not an experimentally verified result in this repository.

The local `.env` is never loaded or inspected by these tools. Credentials in an interactive terminal
are not assumed to exist in an agent subprocess. Launch a future authorized smoke from the trusted
PowerShell session where the backend environment was already configured. No key value should be
printed, copied into command arguments or stored in outputs.

## Prepared live modernization smoke — awaiting authorization

The entry point is `tools/smoke_modernization.py`, with a PowerShell development wrapper.
Without `--live`/`-Live`, it prepares metadata offline and never constructs an SDK client.
Only the two permitted source/rule fixtures are read, from the pinned foundation materialization.
It uses the actual `modernize` function and Modernization schema, not a toy connectivity response.

The command is retained for reproducibility. Do not rerun it during Phase 8A; any additional
request requires explicit authorization. From the configured PowerShell session:

```powershell
.\tools\smoke_modernization.ps1 -Live
```

The wrapper sets GEMINI_MODEL to the development default. To explicitly choose another model:

```powershell
.\tools\smoke_modernization.ps1 -Model '<explicit-model>' -Live
```

Alternatively use `tools/smoke_modernization.py --live` with GEMINI_MODEL set by the caller.
Limits: one API request, one attempt, 16000 combined token allowance, 45-second HTTP timeout,
60-second shared wall budget, zero program executions, mutants, test proposals or repairs.
Caching remains enabled; no fallback models or hidden SDK retries are introduced. SDK failures
return sanitized type names, not provider messages, tracebacks, credentials or generated source.
Only source/candidate hashes, counts and budget metadata are emitted. A passing smoke confirms
structured modernization and static validation; runtime preservation still requires real execution.

Initial preparation and automated testing used injected doubles only. The owner has now reported
a genuine successful live modernization smoke on gemini-3.5-flash-lite (one request). See
[LIVE_GEMINI_SMOKE_EVIDENCE.md](LIVE_GEMINI_SMOKE_EVIDENCE.md) for exact metadata and provenance.
The generated candidate/rules/details were not persisted by the smoke implementation. Runtime
execution remains not_run. 16000 denotes the reserved token allowance; actual provider usage and
measured latency were not retained. No credential contents were inspected and no new API call was
made while recording that evidence. Real Docker validation remains pending.

## Checks

```powershell
.\.integration\venv311\Scripts\python.exe -m pytest -q backend/tests/pipeline
.\.integration\venv311\Scripts\python.exe -m compileall -q backend/app/pipeline backend/tests/pipeline tools/smoke_modernization.py
```

Baseline before this phase: 148 passing tests on Python 3.11.18. New tests cover coordinator
lifecycle, unchanged human candidates, defect/error separation, bounded partial results, stale-write
rejection, candidate-bound mappings, review validation and the offline/live smoke gate. All live-path
automated tests inject fake gateways; no credentials or network access are required.


Historical pre-handoff checkpoint: 169 tests passed on Python 3.11.18 (148 prior tests plus 21 new tests).
The combined current result is 176 after the seven callback/entry-point integration tests.
The full run completed in 2.29 seconds. Source compilation and Git whitespace checks passed.
The PowerShell wrapper was syntax-checked without invocation. A focused coordinator regression
initially failed because a rejected input was deduplicated across different targets; target-aware
retry/upsert and preserved witnesses fixed it. That checkpoint had zero failures; the current combined suite also has zero failures.

No live smoke command was invoked. A unit test enters the live branch only with an injected
ScriptedGemini double; it exercises the actual modernization validation without an SDK request.


Backend handoff: see [PIPELINE_INTEGRATION.md](PIPELINE_INTEGRATION.md) for the implemented
initial/reverification entry points, bound callbacks, persistence requirements and the latest
owner-reported unpublished sandbox update. Combined testing against that update is pending its commit.


## Final consolidation audit before Phase 8

All L1-L4 modules/tests are present in the main working tree (the original component work is
committed at 8fb8d90). Coordinator, review, service, smoke and integration changes are also present;
no subagent worktree merge is pending. No new feature or code change was made during this audit.
All eleven core modules import, no duplicate top-level definitions or conflicting entry paths were
found, and the named entry points/service delegate to the same coordinator.

Re-run: `.integration/venv311/Scripts/python.exe -m pytest -q backend/tests/pipeline --junitxml=.integration/phase67-audit.xml`.
Result: **176 passed in 2.23s**, no failures/errors/skips. Breakdown: foundation 44, intelligence 28,
verification 38, mutation 17, gaps 20, mock core integration 2, orchestration/review 16,
smoke gate 4, backend-facing entry integration 7. This supersedes earlier totals.

Compilation, pip check and git diff --check passed. Git emits only the existing LF-to-CRLF
conversion notice. Executor's AST is identical to Phase 1B and contracts.py is unchanged from HEAD.
Public schema dependencies remain byte-identical to pinned commit 9d433f32ce60ae06fc10787b52a420db71a847e4.
Mock-produced public verification/mutation/generated-test/evidence JSON round-trips successfully;
invalid candidate binding, mixed provenance and engine-issued approval were rejected.
`.env` is ignored by .gitignore and untracked, verified via Git metadata without opening it.

The PowerShell smoke wrapper was parsed, not invoked. Its default model is configuration outside
the engine, both paths resolve from the script location, and native exit status is propagated.
The live branch remains one attempt/request, 16000 token allowance, 45-second HTTP timeout and
60-second cooperative wall budget. No dotenv read, credential dump, fallback model, or generated
program execution is present. No live Gemini request or real Docker validation was performed.

Phase 8 integration preparation can begin. The first genuine Gemini structured-modernization smoke has now succeeded. Runtime demonstration
validation still requires a retained candidate, explicit authorization for any new Gemini request,
Rachana's adapters/trigger wiring, combined fake-Docker tests using ran(), and real Docker validation.
Her commit 41b831cd691041044ad442172ccb74afc21c4d6c has now been inspected read-only; see
[PHASE_8A_COMPATIBILITY.md](PHASE_8A_COMPATIBILITY.md). Production atomic run claims,
blocking edits to active input suites, full version history and raw-witness storage remain backend
integration responsibilities; the local lock and checkpoint checks are not distributed transactions.


Subsequent infrastructure result: nine existing real Docker tests now pass in the detached sandbox
checkout on Windows/Docker Desktop WSL 2, with zero skipped tests. Docker installation and this
Desktop sandbox validation are no longer blockers. Native Linux-host and combined core/runtime
validation remain separate. See [PHASE_8A_DOCKER_VALIDATION.md](PHASE_8A_DOCKER_VALIDATION.md).

Current Phase 8A correction pin is 41b831cd691041044ad442172ccb74afc21c4d6c. The 207-test suite also
passes a pristine checkout without pre-existing temp/schema dependencies. Ubuntu Linux-home tests
executed with zero skips and found two UID/write-permission failures (7 pass); the original Windows
9/9 result was not repeated. Production readiness remains gated on the sandbox-owned correction.
