# Pipeline integration contract for Rachana

Owner: Luzain. Implemented core entry points below are available on `luzain/core-verification`.
Current combined core validation: **316 passed** on Python 3.11.18 (268 baseline plus 48 final-QA regressions), preserving the original 176-test baseline. The earlier 169 count is a
historical checkpoint before seven backend-facing entry-point tests were added.
No backend trigger registration, persistence adapter or sandbox implementation is installed by
this change. Imports have no registration, SDK initialization or execution side effects.

Dataset provenance and reproducible RunCreate preparation are in [PHASE_8B_DATASET_INTEGRATION.md](PHASE_8B_DATASET_INTEGRATION.md).
The zero-Gemini real strengthening replay, mapping refinements and remaining bounded gaps are
recorded in [PHASE_8C_CORRECTION_VALIDATION.md](PHASE_8C_CORRECTION_VALIDATION.md).
Final QA and the exact freeze handoff are in [FINAL_CORE_QA.md](FINAL_CORE_QA.md) and
[CORE_FREEZE_HANDOFF.md](CORE_FREEZE_HANDOFF.md).

## Implemented entry points

Location: `backend/app/pipeline/orchestration.py`.
All functions are synchronous and blocking; they return the existing `app.reports.EvidenceReport`.

```python
def initial_modernization(
    run_id: int, *, store: RunStore, gemini: GeminiGateway,
    execute: Executor, budget: Budget,
) -> EvidenceReport: ...

def reverify_candidate(
    run_id: int, *, store: RunStore, gemini: GeminiGateway,
    execute: Executor, budget: Budget,
) -> EvidenceReport: ...

def run_pipeline(
    run_id: int, *, store: RunStore, gemini: GeminiGateway,
    execute: Executor, budget: Budget,
) -> EvidenceReport: ...
```

- `initial_modernization` requires persisted `python_source is None`. It invokes structured Gemini
  modernization, persists the resulting actual candidate and rule mappings, then verifies,
  mutates, strengthens and rescores within the shared budget. It refuses to overwrite any candidate.
- `reverify_candidate` requires an existing nonempty persisted Python source. It verifies that exact
  source and never retranslates or implicitly repairs a human edit. Contextual test proposals can
  still use Gemini when deterministic boundaries are unavailable and API budget permits.
- `run_pipeline` retains the original automatic dispatch: translate only when the candidate is None.
  Backend triggers should prefer the explicit entry points so a wrongly routed trigger is rejected.

Mode preconditions and the running-state check occur inside the same local coordinator lock.
An empty string is not an initial-modernization request; store null for an absent candidate.

## Implemented dependency-bound service and callbacks

Location: `backend/app/pipeline/integration.py`.

```python
class PipelineService:
    def __init__(
        self, *, store: RunStore, gemini: GeminiGateway, execute: Executor,
        budget_factory: Callable[[], Budget] = Budget,
    ) -> None: ...

    def initial_modernization(self, run_id: int) -> EvidenceReport: ...
    def reverify_candidate(self, run_id: int) -> EvidenceReport: ...
    def on_initial_run(self, run_id: int) -> None: ...
    def on_candidate_edit(self, run_id: int) -> None: ...
```

The `on_*` methods intentionally return None and persist results through RunStore. They are the
synchronous background callbacks. The result-returning methods are useful to worker jobs or tests.
The provided gateway and executor instances are reused; `budget_factory()` is called once per
attempt and must return a new Budget. Do not pass the same spent Budget back from the factory.

No dependency is constructed implicitly. In particular, service construction reads no credentials,
does not instantiate an SDK client, and does not test Docker availability. The backend supplies:

```python
# Illustrative Rachana-owned startup wiring; NOT installed by the core package.
from app.pipeline.contracts import Budget, Executor, RunStore
from app.pipeline.intelligence import GoogleGeminiGateway
from app.pipeline.integration import PipelineService
from app.pipeline_hooks import register_reverify


def wire_pipeline(store: RunStore, execute: Executor):
    gateway = GoogleGeminiGateway()  # trusted server environment; no dotenv loader here
    service = PipelineService(store=store, gemini=gateway, execute=execute,
                              budget_factory=Budget)
    register_reverify(service.on_candidate_edit)  # exactly once per process startup
    return service, gateway
```

Keep `service` available to the creation route/worker for initial triggers. Close `gateway` once
at application shutdown using its implemented `close() -> None`. Avoid reinitializing it for every
job: its bounded memory cache should survive across runs. No automatic model switching exists.

Configure GEMINI_MODEL in the backend process environment (development: gemini-3.5-flash-lite).
Credentials must be provided to that same trusted process; an interactive terminal's environment
is not assumed to be inherited. Never print credentials or inspect/dump `.env` for troubleshooting.
Handle gateway initialization failures at startup as configuration errors, with sanitized logging.
This example is not a live call and has not been executed with real credentials in this session.

## Required frozen dependency interfaces

These remain defined in `backend/app/pipeline/contracts.py`:

```python
class Executor(Protocol):
    def __call__(self, request: ExecuteRequest, *, budget: Budget) -> ExecuteResponse: ...

class GeminiGateway(Protocol):
    def generate(self, prompt: str, schema: type[ResponseT], *, budget: Budget,
                 max_tokens: int) -> ResponseT: ...

class RunStore(Protocol):
    def get(self, run_id: int) -> Run: ...
    def update(self, run_id: int, update: RunResultsUpdate) -> Run: ...
```

Execution requests/results are the authoritative `app.schemas` models. Public reports remain
`app.reports` version 1. No replacement execution, report or persistence schemas are introduced.

The production Executor adapter is Rachana's integration boundary. It must honor request mode,
reserve case executions atomically against the shared Budget, delegate execution to the sandbox,
and return real result IDs/order/status/truncation/provenance. The core's execute_checked helper
validates the model boundary and passes the remaining timeout allowance; it does not implement
container timeouts, marker handling, Docker probing or cleanup. An executor must never return
mock transcripts labeled docker. The missing-budget-charge compatibility fallback is for sequential
doubles only, not a substitute for atomic production executor accounting.

Default core verification remains isolated. Explicit BatchExecutor(validated_executor) binding
can promote multi-case COBOL requests to compile-once batch; Python and single cases retain mode.
This is conditional opt-in, not activated by ordinary trigger wiring. Ubuntu Linux-home batch
compilation currently fails host write permissions; do not enable it there before the sandbox fix. Do not silently change response.mode or attach batch compile
metadata to an isolated response. The pinned implementation has been inspected; Windows tests
passed, while the Ubuntu filesystem failures remain unresolved. Final core replay keeps batch disabled.

## Persistence and lifecycle requirements

Persist the run and commit its creation transaction BEFORE scheduling a callback. RunStore.get
must return a complete fresh Run model or raise for a missing run. Required input state includes:

- A persisted run ID, name, created_at, COBOL source, and a non-running status.
- An explicit nonempty TestCase suite with unique nonempty IDs; supported record stdin includes END.
  There is no implicit fixture loading or fallback test dataset in the coordinator.
- python_source=None for initial modernization; the exact stored candidate for reverification.
- Optional source-linked rules using RuleContract keys. Use the fixture adapters for development
  data conversion; do not pass raw rule_id/source_lines fixture dictionaries as API rule metadata.

The coordinator marks the run running itself. Do NOT pre-set Run.status=running before calling it:
that state is rejected as already active. A durable scheduler claim must be separate from that status
or integrated through a future agreed claim mechanism; it is not part of today's frozen RunStore.

RunStore.update is a partial update with the same semantics as RunResultsUpdate:

- Preserve omitted fields; explicit None clears fields. Do not serialize using exclude_none=True.
- Validate v1 report payloads using existing backend validators. Do not bypass lifecycle/validation
  by adding a second SQL writer or replacing the whole row with a partial document.
- Commit each update atomically before returning the full persisted Run. The final update publishes
  status, test suite, verification, mutation, evidence and progress together.
- Prevent competing edits to COBOL, candidate and test inputs during active processing, and use
  production transaction/claim checks where multiple workers can write. Core checks sources and
  complete input-suite fingerprints at checkpoints, but does not provide a distributed atomic claim
  or transaction-level test-suite edit lock.
- Support execution from background threads: no request-scoped database connection may outlive its
  scope. Existing persistence owns transactions, migrations and progress.updated_at timestamps.

On claim, stale verification/mutation/evidence are cleared. A generated candidate and its rich rule
metadata are persisted before verification. Rule metadata includes candidate_sha256 to bind Python
mappings; mappings not bound to the current candidate are cleared and flagged after edits.
The final evidence also binds the complete input suite via the compatible SHA-256 limitation entry
used by review.build_review_report. Preserve that entry unchanged in stored evidence/exports.

## Trigger wiring

**Initial creation:** after the existing creation transaction commits, schedule exactly one callback:

```python
background.add_task(service.on_initial_run, created_run_id)
```

This is a proposed addition to Rachana's creation handler, not an already modified route. The prior
create_run stores pending runs but has no initial trigger. If creation intentionally imports an
existing candidate, schedule service.on_candidate_edit instead of on_initial_run. Do not schedule both.

**Candidate edit:** the existing hook contract is register_reverify(fn: Callable[[int], None]).
Register service.on_candidate_edit once at startup. Existing candidate-edit/eligible PATCH handlers
clear stale evidence and call request_reverify; do not add a second direct callback to those routes.
The persisted candidate and the pending state must be committed before the registered hook runs.

These functions block. Use synchronous FastAPI background tasks or a managed worker/thread;
never call them directly on an async request event loop. The callback return value is not an HTTP
response. The UI should poll the existing run/progress routes for persisted state.

## Exact progress and result behavior

The coordinator currently emits these stage labels (conditional stages can be absent):

| Stage | Meaning |
|---|---|
| starting | Run claimed; stale reports cleared |
| translating | Initial modernization only |
| comparing | Baseline COBOL/candidate execution and comparison |
| mutation_testing | Generate and score independent temporary mutants |
| generating_tests | Analyze survivors and validate targeted proposals |
| reverifying | Verify the actual candidate on the strengthened suite |
| rescoring_mutations | Rescore existing mutant sources without generating more |
| awaiting_review | Completed processing; human review required |
| incomplete | Failed processing with retained partial execution evidence |

Progress.completed and total are not populated by this coordinator; do not invent percentages.
For failures before any execution evidence exists, the last stage is retained with a sanitized
failure message. No execution_mode is fabricated just to fill a report.

completed is not a passing verdict. Baseline mismatches are reviewable completed runs with no
mutation score. Baseline execution errors fail the run. Bounded mutation/gap analysis can finish
with explicit unresolved limitations. Some failures return persisted partial EvidenceReport;
failures before evidence raise BudgetExceeded or sanitized PipelineFailure after marking failed
when the run was successfully claimed. Failures before claim cannot guarantee a status update.

PipelineConflict rejects a running run, a busy local coordinator, a wrong entry mode, or changed
source or input suite. It does not force-fail another active job or overwrite a newer candidate. Checkpoint writes
refuse stale sources/suites; this is not an atomic distributed compare-and-swap. The current nonblocking
process-wide lock serializes all local pipeline jobs. Infrastructure must queue/serialize work and
surface scheduling conflicts, rather than launch unlimited background jobs or retry in a tight loop.
A hook response of queued means scheduled, not that execution started or completed. Source-change
conflicts may leave status reconciliation to the job owner; never publish stale evidence to fix it.
Only log sanitized error types/status; background callbacks intentionally allow errors to propagate
to the infrastructure for job accounting.

## Sandbox handoff status and testing boundary

Current inspected commit: **41b831cd691041044ad442172ccb74afc21c4d6c**. Its source is now
available locally and Phase 8A read-only inspection confirms signature/public-model compatibility;
see [PHASE_8A_COMPATIBILITY.md](PHASE_8A_COMPATIBILITY.md). Its commit message reports **363 passed
and 10 skipped tests**, not independently reproduced here. The earlier handoff described these
fixes while uncommitted. Reported
behavior: batch uses an isolated container per test case with COBOL compiled once; fake Docker
runners emit unique start/finish markers; missing markers cause a direct Docker availability check;
in-container timeout and cleanup handling have been added. Windows real Docker validation and
standalone core replay have since passed; native Linux-host and production adapter validation remain separate.

The inspected commit is available; access to any later uncommitted changes is not assumed. The
preparer now pins 41b831cd691041044ad442172ccb74afc21c4d6c under Phase 8A Task C. Public
model definitions match; schemas.py differs only in comments. No merge, fetch, repin or security-code
copy was performed. Historical descriptions of the earlier sandbox are not claims about these fixes.

- Core unit/coordinator tests continue using ScriptedExecutor, ScriptedGemini and the existing
  deterministic mock runtime. They do not emulate marker, timeout or cleanup internals.
- Sandbox-level integration tests must reuse ran() from Rachana's updated backend/tests/fakedocker.py
  from the inspected commit: ran(cmd, rc=0, out=b"", err=b"", finished=True). No replacement fake
  marker implementation is supplied by core. Combined adapter testing remains Phase 8B work.
- Phase 8A inspected the commit, execution/schema signatures and ran() helper. Next review the
  production adapter against the frozen Executor boundary, run both suites and combined adapter/hook
  tests, then track real Docker validation separately. Fake-Docker tests do not validate Docker.

## Current checks

Core baseline before this handoff: 169 passing tests on Python 3.11.18.
New tests cover guarded dispatch, unchanged candidate reverification, synchronous callbacks,
fresh per-attempt budgets, persisted reports and conflict propagation. Run:

```powershell
.\.integration\venv311\Scripts\python.exe -m pytest -q backend/tests/pipeline
```

The owner has now reported a successful genuine live modernization smoke; see
[LIVE_GEMINI_SMOKE_EVIDENCE.md](LIVE_GEMINI_SMOKE_EVIDENCE.md). Generated output was not persisted;
no runtime behavior was verified. No additional request is authorized or attempted. No credential,
.env content, held-out evaluation asset or teammate uncommitted file was inspected.

Validation: 176 core tests passed (169 prior + 7 entry-point integration tests), zero failures.
Python compilation and Git whitespace checks passed. No live Gemini or Docker execution ran.


Final audit: initial/reverification signatures and progress stages match runtime inspection.
All core modules import and public v1 evidence validates against the unchanged pinned schema files.
The frozen Executor AST matches Phase 1B. No live request, branch merge or commit was performed.
The service/store/executor startup example remains Rachana-owned wiring, not an already installed
backend adapter. Full candidate history and raw generated-test witnesses need the agreed artifact
storage integration; the public v1 persistence model contains hashes/summaries rather than those files.


Latest sandbox validation: the isolated pinned checkout now passes all nine existing real-Docker
tests on Windows/Docker Desktop 29.10.1 (desktop-linux, WSL 2), with zero skips. Images built,
UID 10001/read-only root/writable output mounts/timeouts/network restriction/output bounds passed,
and no test containers or sandbox temp directories remained. This supersedes the earlier pending
Desktop validation status, but does not validate a native Linux host or the combined core adapter.
See [PHASE_8A_DOCKER_VALIDATION.md](PHASE_8A_DOCKER_VALIDATION.md) for exact fail-closed commands.


Phase 8A completion: see [PHASE_8A_COMPLETION.md](PHASE_8A_COMPLETION.md). Core and pristine-checkout
suites each pass 207. Authoritative backend paths are visible to Git; semantic preparation accepts
comments/CRLF but rejects real constraint/validator changes. Ubuntu integration is now enabled;
its Linux-home run is 7 passed / 2 failed / 0 skipped, with actual work/build directories owned
1000:1000 mode 0755 while containers run UID 10001. Fix scoped sandbox write access before
production Linux-filesystem/batch enablement. No core scheduling or sandbox workaround was added.
