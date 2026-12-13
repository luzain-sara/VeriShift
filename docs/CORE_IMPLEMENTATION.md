# Core intelligence and verification: Phases 2–5

Historical Phase2-5 record. Current final QA, real replay and freeze gates are in
[FINAL_CORE_QA.md](FINAL_CORE_QA.md); exact integration interfaces are in
[CORE_FREEZE_HANDOFF.md](CORE_FREEZE_HANDOFF.md).

This implementation uses the Phase 1B contracts unchanged. Public models remain the pinned,
unchanged `app.schemas` and `app.reports` dependencies. No startup wiring, production executor,
frontend changes, branch merges, commits or pushes are included.

## Setup

Run the foundation preparation from `PHASE_1B_FOUNDATION.md`, then install:

```powershell
.\.integration\venv311\Scripts\python.exe -m pip install -r backend/requirements-core.txt
.\.integration\venv311\Scripts\python.exe -m pytest -q backend/tests/pipeline
.\.integration\venv311\Scripts\python.exe -m compileall -q backend/app/pipeline backend/tests/pipeline
```

`requirements-core.txt` adds the official `google-genai==1.55.0` SDK to the existing foundation
pins (`pydantic==2.14.4`, `pytest==9.2.0`). The isolated test runtime is Python 3.11.18. Exact resolved package versions are recorded in
`backend/requirements-core.lock` for repeatable setup.
The complete production backend still needs Rachana's other files and dependency requirements.

## Component APIs

- `intelligence.modernize`: structured explanations, rules, mapped candidate, uncertainties.
- `intelligence.GoogleGeminiGateway`: configured official SDK, bounded attempts and memory cache.
- `intelligence.propose_tests`: contextual suggestions, never accepted execution evidence.
- `intelligence.suggest_repair`: budgeted unexecuted suggestion, never applied automatically.
- `verification.compare` / `verify`: exact default observable comparison and v1 reports.
- `verification.execute_checked`: shared execution-boundary validation and budget/deadline checks.
- `verification.report_from_results`: explicit reuse of trusted execution snapshots.
- `mutation.generate_mutants`: unexecuted single-edit MutationPlan objects.
- `mutation.mutate`: baseline-checked, bounded mutation execution and v1 artifacts.
- `gaps.strengthen`: execution-validated targeted tests and candidate reverification.

Executable signatures remain defined by `contracts.py`. Each agent owns only its corresponding
module and test file; the lead owns shared contracts, dependencies and cross-component tests.

## Evidence and budgets

Exact comparison includes stdout, stderr, exit code and output-file presence/content. Explicit
normalization requires `ComparisonPolicy(exact=False, allowed_normalizations=[...])`. Only existing
`crlf_to_lf` and `strip_trailing_spaces` options are supported; raw results remain unchanged.
Errors, truncation, invalid result IDs and mixed mock/Docker provenance cannot become matches.

Executors own execution reservations. `execute_checked` validates capacity before dispatch, clamps
request timeout to remaining budget, and fills missing reservations for sequential compatibility
doubles. That fallback is not concurrent production accounting; a real executor must reserve
atomically itself and enforce process deadlines. All components share the same Budget instance.

Mutation requires a successful matching baseline for the same exact candidate, policy, stable case
IDs and provenance. The caller must preserve original TestCase inputs: the frozen public baseline
schema has no input hashes, so it cannot prove that a case's stdin/files were unchanged. Do not use
it as a cache key by itself. Cached-result reuse must also bind source, input and execution context.

Each mutant is derived from unchanged candidate text with one source edit. P0 operators are
`> -> >=`, `< -> <=`, `== -> !=`, threshold +/-1, and selected source-mapped numeric constants
(including Decimal values). Infrastructure failures and truncated evidence are not scored as survivors
or kills; incomplete analysis is explicit. Runtime/compile failures are invalid; timeouts are separate.
Suspected equivalence is not inferred from passing tests. Arithmetic/rounding operators remain outside this bounded operator set; this is a coverage limitation.

Gap generation derives thresholds from original/mutant AST differences, associates rule context,
and considers representable neighboring values. It validates the existing loan protocol and
conservative domain, deduplicates proposals, and uses COBOL/candidate/mutant evidence. Candidate
mismatches are recorded separately; a mutant crash alone never establishes an accepted test.
Strengthening runs verification against the unchanged actual candidate. GapResult retains raw
witnesses; its frozen shape has no VerificationReport field, so production orchestration must retain
or regenerate the final report when assembling persistent evidence.

## Gemini configuration and smoke test

Set `GEMINI_API_KEY` and `GEMINI_MODEL` in the trusted backend process environment. Do not put either
credential value in source, test records, reports or sandbox files. Models are never hardcoded.
Static AST/import/protocol-marker/source-line checks reject obvious bad output; they do not establish
behavioral preservation or form a security sandbox. Programs execute only through the injected runtime.

A bounded live smoke test, when configuration is available, can call:

```python
from pydantic import BaseModel
from app.pipeline.contracts import Budget
from app.pipeline.intelligence import GoogleGeminiGateway

class Smoke(BaseModel):
    message: str

gateway = GoogleGeminiGateway(attempts=1, request_seconds=15, cache_size=0)
try:
    result = gateway.generate('Return a short connectivity confirmation in the requested schema.',
                              Smoke, budget=Budget(max_api_calls=1, max_tokens=2000,
                                                   wall_seconds=20), max_tokens=2000)
finally:
    gateway.close()
```

This checks connectivity and structured output, not modernization correctness. Automated tests inject
SDK responses and never require a key. Live source translation must subsequently pass real sandbox
verification. In this session neither key nor model was configured; no live request was attempted.

## Integration scope and next phases

`test_core_integration.py` uses a clearly labeled synthetic mock runtime. It recognizes only its
trusted fixture AST shape and never executes candidate/mutant Python or COBOL. Thresholds 30 and 45
exercise baseline match, threshold-mutant survival, discovered boundary, accepted distinguishing
input, suite strengthening, actual candidate reverification, updated mutation status and validated
v1 evidence. Synthetic transcripts are not measured legacy outputs.

Real Docker execution remains untested and no Docker installation is attempted. Before a live demo,
Rachana must provide startup/initial-run integration and resolve or validate runtime concerns from
Phase 1 (batch timeout classification, writable /work disk bounds, reserved source filenames, and
runtime Python version). Vaishnavi must confirm excluded numeric/lexical edge semantics before the
generator's conservative domain is expanded. No held-out evaluation inputs or defect catalogs are
needed for these components.

Persistent AI caching, automatic repair application, general-purpose data-flow inference and advanced
arithmetic/rounding mutation operators are deferred. Phase 6 orchestration can consume these modules;
Phase 7 live evaluation still depends on genuine Gemini and Docker validation.


## Consolidated validation record

Foundation baseline before implementation: 44 passed on Python 3.11.18.
Final command: `.integration/venv311/Scripts/python.exe -m pytest -q backend/tests/pipeline --basetemp=.integration/pytest-root`.
Result: 148 passed, zero failures (44 foundation, 27 intelligence, 38 verification,
17 mutation, 20 gap generation, 2 cross-component integration).
The combined run completed in 1.23 seconds. Static compilation, `pip check`, and
`git diff --check` passed. Public version-1 reports are round-tripped through authoritative
validators in the tests; the integration test validates final EvidenceReport JSON.

These are automated mock/API-double results only. No live Gemini request or Docker execution
was performed, and the original 44 foundation tests remain unchanged.


## Subsequent live smoke and infrastructure inspection

The historical Phase 2-5 status above predates the owner's successful real Gemini structured-
modernization call. See [LIVE_GEMINI_SMOKE_EVIDENCE.md](LIVE_GEMINI_SMOKE_EVIDENCE.md) for its
reported one-call result, missing generated artifacts, reserved-vs-actual token distinction and
unmeasured latency. Runtime execution was not performed. See [PHASE_8A_COMPATIBILITY.md](PHASE_8A_COMPATIBILITY.md)
for read-only inspection of Rachana's now-available sandbox commit. No further API call or merge
was made while recording these updates.


The later authorized Windows/Docker Desktop run passed the nine existing real sandbox tests with
zero skips; see [PHASE_8A_DOCKER_VALIDATION.md](PHASE_8A_DOCKER_VALIDATION.md). This does not execute
the genuine Gemini modernization candidate or establish native Linux-host compatibility.

Current Phase 8A corrections and final 207-test core/fresh-checkout result are in
[PHASE_8A_COMPLETION.md](PHASE_8A_COMPLETION.md). Batch optimization is explicit opt-in for verified
configurations; Ubuntu Linux-home write-permission failures remain a sandbox-owned blocker.
