# Core freeze handoff for Rachana

Owner: Luzain. Branch: `luzain/core-verification`. This is a core integration contract;
production routes, persistence, scheduling and sandbox corrections remain Rachana-owned.
Final QA evidence and implementation fingerprints are recorded in FINAL_CORE_QA.md.
Public schemas and frozen interfaces are unchanged.

## Exact imports and entry points

```python
from collections.abc import Callable
from app.pipeline.contracts import Budget, Executor, GeminiGateway, RunStore
from app.pipeline.intelligence import GoogleGeminiGateway
from app.pipeline.integration import PipelineService
from app.pipeline.orchestration import (
    initial_modernization, reverify_candidate, run_pipeline,
)
from app.reports import EvidenceReport
from app.schemas import ExecuteRequest, ExecuteResponse, Run, RunResultsUpdate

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

All are synchronous/blocking. Prefer explicit initial/reverify entry points over automatic
dispatch. Initial modernization requires persisted python_source=None. Reverification requires
a nonempty persisted candidate and never translates over an edit. The core does not implicitly
repair candidates; suggest_repair returns an unverified suggestion. Validation-harness repair
trials and rollback are not production repair scheduling.

```python
class PipelineService:
    def __init__(self, *, store: RunStore, gemini: GeminiGateway, execute: Executor,
                 budget_factory: Callable[[], Budget] = Budget) -> None: ...
    def initial_modernization(self, run_id: int) -> EvidenceReport: ...
    def reverify_candidate(self, run_id: int) -> EvidenceReport: ...
    def on_initial_run(self, run_id: int) -> None: ...
    def on_candidate_edit(self, run_id: int) -> None: ...
```

## Dependency initialization and trigger wiring

Illustrative Rachana-owned startup wiring, not installed into backend routes by core:

```python
from app.pipeline_hooks import register_reverify

gateway = GoogleGeminiGateway()  # GEMINI_MODEL + credential in the trusted server environment
service = PipelineService(store=production_store, gemini=gateway,
                          execute=production_executor, budget_factory=Budget)
register_reverify(service.on_candidate_edit)  # exactly once per process startup

# Creation transaction must commit first; initial candidate must be None.
background.add_task(service.on_initial_run, created_run_id)
```

Close gateway with gateway.close() at shutdown. Service construction itself performs no SDK
initialization, callback registration or Docker probe. Keep gateway/cache across jobs and use
a fresh Budget for each independent production job. Do not reuse a spent Budget factory.
Use a worker/thread or synchronous background task; do not block an async request event loop.
Candidate-edit handlers should use the existing request_reverify hook after committing the
edit and stale-evidence clearing; do not add a second parallel direct callback.

Server configuration: GEMINI_MODEL (development configuration: gemini-3.5-flash-lite),
GEMINI_API_KEY, and backend VERISHIFT_* Docker/image settings. No model identifier is embedded
in the engine. Credentials must reach that server process; another terminal's environment
is not evidence that they are available. Do not read/log .env or credentials. No model switch
occurs automatically. No provider request was made during final QA.

## RunStore and Executor requirements

```python
class RunStore:
    def get(self, run_id: int) -> Run: ...
    def update(self, run_id: int, update: RunResultsUpdate) -> Run: ...

class Executor:
    def __call__(self, request: ExecuteRequest, *, budget: Budget) -> ExecuteResponse: ...
```

Persist creation before scheduling. get must return a fresh complete snapshot, including
source, candidate, initial test cases, rich RuleContract metadata and status. update is partial:
omitted fields remain unchanged and explicit None clears fields. Validate versioned reports;
commit updates atomically before returning a fresh Run. The final suite/reports/progress/status
must become visible together. No request-scoped DB connection may leak into a background job.

Do not set Run.status=running before calling the coordinator: it rejects that state. A durable
scheduler claim must be separate or use an explicitly agreed lifecycle integration. The core
has a process-wide nonblocking lock, not distributed scheduling. Queue jobs; do not retry in
a tight loop. Workers must reconcile PipelineConflict and release their own durable claims.

Checkpoint guards now check both source/candidate and the complete input-suite hash. A
concurrent input edit is preserved and raises PipelineConflict instead of being overwritten.
This is not an atomic distributed compare-and-swap: backend transactions must prevent edits
between get/update and provide candidate/suite version consistency. A conflict can leave the
old job's running status for its owning worker to reconcile; core deliberately does not
overwrite a newer job or edit to force a status change.

Executor must reserve case executions before launching, respect remaining timeouts, preserve
request source/stdin/files/IDs/options, and return exactly ordered IDs, actual statuses, output
files, truncation and Docker provenance. The core rejects mutation of a dispatched request.
Delegate all compilation, markers, timeout/security limits and cleanup to the pinned sandbox;
do not reproduce them in the adapter. Never label a fake result docker. Final QA/replay uses
isolated mode only; batch is not enabled. Public models come from app.schemas/app.reports.

## Evidence and progress behavior

Progress: starting, translating (initial only), comparing, mutation_testing, generating_tests,
reverifying, rescoring_mutations, awaiting_review; failed partial runs may report incomplete.
Conditional stages can be absent. Do not invent percentages from these stage labels.

completed means processing ended for review, not equivalent or approved. Candidate mismatches
are reviewable evidence; infrastructure errors remain errors. Bounded mutation/gap work can
retain survivors/limitations. The core never sets human approval. Preserve the input-suite
SHA256 evidence limitation and candidate hashes unchanged in persistence/exports.

QA behavior changes: ambiguous/unverified automatic mappings no longer authorize semantic
targeting; malformed rule IDs and response-access errors fail safely; copied LoanRecords are
revalidated at serialization; comparison policy is snapshotted; generated-case inputs and
target kills must agree with final evidence before review readiness is reported. A missing
or inconsistent target rescore makes review incomplete rather than inventing a kill.

## Remaining teammate work

- Install/review production RunStore and Executor adapters against these exact interfaces.
- Wire initial creation and existing edit hooks with transaction/worker ownership guarantees.
- Run combined production backend/adapter/hook tests; standalone validation is not that test.
- Correct UID10001 writable mounts on the Ubuntu Linux-home filesystem. Windows Docker
  validation is successful; native Linux-host validation remains separate.
- Resolve writable-workspace disk-growth limits and any later sandbox changes in the
  infrastructure component; no workaround or scheduling replacement was added to core.

Pinned dependencies: infrastructure 41b831cd691041044ad442172ccb74afc21c4d6c; dataset
df13c3568b8d4aa5e105557a54b7d99154f57f69. Development bootstrap schema copies must not be
committed as Luzain implementations; use Rachana's authoritative tracked modules in integration.
