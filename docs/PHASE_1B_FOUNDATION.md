# Phase 1B: frozen development foundation

Historical Phase 1B record. Current portability/schema/batch corrections and **207-test**
validation are documented in [PHASE_8A_COMPLETION.md](PHASE_8A_COMPLETION.md).
Owner: Luzain. Branch: `luzain/core-verification`.

## Integration strategy

The public types are Rachana's actual `app.schemas` and `app.reports`, not local replacements.
`tools/prepare_foundation.py` reads an explicit allowlist of Git blobs from pinned commits:

- Backend: `41b831cd691041044ad442172ccb74afc21c4d6c`.
- Legacy: `df13c3568b8d4aa5e105557a54b7d99154f57f69` (Phase 8B reviewed dataset; the three allowlisted blobs are unchanged from the earlier pin).

It materializes unchanged `backend/app/__init__.py`, `schemas.py`, and `reports.py` in their
normal import locations. These authoritative paths are no longer excluded by .gitignore;
materialized files are visible to Git for deliberate integration review. They are not maintained
as a competing implementation. It also materializes only `samples/loan_processing.cob`,
`samples/business_rules.json`, and `evaluation/initial_tests.json` under `.integration/legacy/`.
No directory-wide evaluation scan occurs; reference Python and held-out assets are unnecessary.
All destinations are checked before writes. Existing authoritative modules with identical executable
ASTs are preserved, allowing comments/newlines without weakening fields, defaults or validators.
Semantic schema differences and any differing legacy fixture content cause an error. No checkout, merge, switch, fetch, teammate source edit, or program execution occurs.
If these commits are absent, obtain the named teammate refs before preparation; there is no
fallback schema or network fetch. After team integration, tracked authoritative files occupy the
same paths and imports remain unchanged. Re-pin only after reviewing upstream contract changes.

### Setup and checks (PowerShell, repository root)

```powershell
py -3.11 -m venv .venv-foundation
.\.venv-foundation\Scripts\python.exe -m pip install -r backend/requirements-foundation.txt
.\.venv-foundation\Scripts\python.exe tools/prepare_foundation.py
.\.venv-foundation\Scripts\python.exe -m pytest -q backend/tests/pipeline
```

The existing `.venv` points to a missing Python 3.11 installation and was not modified.
For this session only, Python 3.11.18 was downloaded under `.python-foundation/`, and the
3.11 test environment is `.integration/venv311/`. The preliminary `.venv-foundation/` uses
Python 3.14. Neither runtime nor environment is committed. Repeat the checks locally with:

```powershell
.\.integration\venv311\Scripts\python.exe -m pytest -q backend/tests/pipeline
```

The tested direct dependency versions are pinned in `requirements-foundation.txt`.
This foundation does not need FastAPI, Docker, Google credentials, or a Gemini SDK.
The complete backend will need Rachana's remaining files and requirements later.

## Stable internal interfaces

`app.pipeline.contracts` owns `ProtocolSpec`, `RuleContract`, `Modernization`,
`MutationArtifacts`, `GapResult`, `Budget`, `GeminiGateway`, `Executor`, and `RunStore`.
It imports all public execution/report types from Rachana. Pydantic internal models forbid
unknown fields; field rebinding is frozen. Nested public models and collections are not deeply
immutable: treat artifacts as snapshots and validate again after serialization or editing.

Executable component Protocols in that module are the authority for signatures:

- `Modernizer.__call__`: COBOL, protocol, rule context; injected Gemini and budget -> Modernization.
- `Comparator.__call__`: COBOL/Python ExecResult; origin and public ComparisonPolicy -> CaseComparison.
- `Verifier.__call__`: COBOL, candidate, TestCase list; executor, policy, budget -> VerificationReport.
- `Mutator.__call__`: candidate, rules, cases; baseline, executor, policy, budget -> MutationArtifacts.
- `GapEngine.__call__`: COBOL, candidate, mutation artifacts, cases, rules, protocol;
  Gemini, executor, policy, budget -> GapResult.

The shared Executor accepts `(ExecuteRequest, *, budget: Budget) -> ExecuteResponse`.
This deliberately adds a shared budget to the Phase 1 conceptual signature. The lead-owned
future live adapter will wrap the existing sandbox and normalize isolated/batch return shapes.
No implementation agent needs to invoke the sandbox directly.

`GeminiGateway.generate(prompt, schema, *, budget, max_tokens)` returns a validated instance
of the supplied Pydantic schema. `max_tokens` reserves a conservative combined request/response
allowance, not just output tokens. A real gateway must check estimated input plus capped output
against that allowance, bound retries, enforce request deadlines, and never run generated code.
SDK-specific code belongs solely to L1. Credentials stay in backend environment variables.

`RunStore.get(run_id) -> Run` and `update(run_id, RunResultsUpdate) -> Run` use existing public
models. The future production adapter must preserve the backend's validation, lifecycle,
staleness and concurrency rules; it must not implement an independent SQL persistence layer.

`Modernization.validate_sources(cobol)` checks unique IDs and line bounds against both sources.
`RuleContract` line lists are ordered source anchors, not an automatic coverage measure or a claim
that all lines between anchors execute. Conditions and expected behavior are descriptive strings;
do not evaluate them. `public_metadata()` preserves anchors in frontend-compatible keys.

`MutationArtifacts` contains the existing MutationReport plus temporary source keyed by mutant ID.
IDs and SHA-256 hashes must agree. Call `validate_candidate(candidate)` at the component boundary.
Never store a mutant in the run's `python_source`. Unresolved infrastructure outcomes remain
internal reasons and evidence limitations; do not fabricate an unsupported public status.

`GapResult` contains strengthened cases, public GeneratedTest objects, raw execution witnesses,
and remaining gaps. Accepted targeted tests require successful untruncated COBOL evidence,
matching case IDs, target results, one execution provenance, and an observable target distinction.
This invariant is not a substitute for L4's domain validation or L2's comparison policy. Rejected
proposals may remain in `generated_tests`, but must not be added as accepted suite members.
Full witness/candidate-history persistence needs later coordination; existing strict reports cannot
accept arbitrary new fields. Mock witnesses establish contracts, never real verification results.

## Supported loan protocol

One ASCII record per line: `ID|BALANCE|RATE|DAYS`, with LF newlines and a final `END\n`.
`LoanRecord` uses Decimal, never binary float, for balance and rate. Generated records use:

- ID: 1..10 ASCII letters/digits/underscore/hyphen.
- Balance: 0..499999749.99, at most two fractional places.
- Rate: 0..100, at most two fractional places.
- Days: integer 0..9999.
- Batch size: 1..9999, further restricted by the shared execution budget.

The balance cap ensures even 100% interest plus 500.00 penalty remains within the COBOL
999999999.99 total field. It is a deliberate MVP restriction, not a claim that higher inputs are
invalid in the legacy system. Decimal exponent syntax, floats, signed zero, fractional days,
whitespace variants, oversized records, malformed records and EOF termination are unsupported.
They raise validation errors rather than being guessed or silently truncated.

`parse_record` validates existing text. `serialize_records` emits canonical two-decimal values
and explicit termination. `initial_cases` preserves each original fixture record verbatim, adds
`\nEND\n`, and maps test_id/input to the existing TestCase id/stdin. Initial rule IDs are preserved
without inventing missing coverage annotations. `rule_contracts` preserves all supplied metadata
and validates source anchors. No expected outputs are invented.

`parse_transcript` validates full LF output: prompt before each record, RESULT rows, final prompt,
BATCH_COMPLETE, and exactly four-digit RECORDS_PROCESSED. Amounts are parsed into Decimal;
raw output is retained. Parsing does not authorize normalization or certify financial correctness.
The complete raw transcript remains the comparison default. Candidates must reproduce prompts,
order and padding. CRLF conversion, if later enabled, must use and record the existing public policy.

## Budgets and evidence

One Budget instance is shared across components and retries; never reset it inside a loop.
Defaults: 8 API requests, 40000 token allowance, 500 case executions, 40 mutants, 30 proposals,
2 repairs, 600 seconds wall time, 10 seconds per case. Defaults are configurable.

`reserve(...)` atomically reserves nonnegative quantities or raises BudgetExceeded without partial
reservation. Attempts consume reservations even when calls fail; no refunds permit retry loopholes.
An execution is one implementation on one TestCase, including baseline reruns and mutant runs.
Every Gemini attempt reserves a call and token allowance; every proposal, mutant and repair consumes
its corresponding counter before work starts. `timeout()` gives min(case limit, wall time remaining).
A monotonic clock is injectable. Reservations are lock-protected for threads in one process; this is
not a distributed job budget. Remaining time checks are cooperative: production API/sandbox calls
must set real timeouts and check time after calls. The budget cannot forcibly stop arbitrary callbacks.

Future live Executor requirements: validate unique IDs and source/request limits, reject unsafe or
reserved input filenames (including program.py/program.cbl), enforce remaining timeout, reserve
executions, use only the existing sandbox, preserve result IDs/order/status/truncation, and copy real
execution provenance. No host fallback. Direct sandbox calls otherwise bypass HTTP request limits.
Keep isolated mode as default. Batch timeout classification and writable /work disk limits remain
Rachana integration concerns, pending real Docker validation.

## Deterministic doubles

`app.pipeline.testing` exposes ScriptedExecutor, ScriptedGemini and MemoryRunStore.
ScriptedExecutor checks exact expected requests and result IDs/order, reserves execution budgets,
and forcibly labels copied results `mock`. ScriptedGemini consumes queued JSON, reserves API/token
allowances and validates the requested schema. Both fail when scripts are exhausted; neither has
an execution or network fallback. MemoryRunStore deep-copies public models and validates versioned
reports; it is a test double, not a replacement for backend lifecycle/concurrency enforcement.
Tests may create explicitly synthetic metadata and transcripts; none is measured COBOL behavior.

## Ownership and next implementation boundary

| Owner | Exclusive implementation files | Exclusive tests |
|---|---|---|
| Lead | contracts.py, adapters.py, testing.py, future orchestration.py | test_foundation.py, future test_orchestration.py |
| L1 | intelligence.py | test_intelligence.py |
| L2 | verification.py | test_verification.py |
| L3 | mutation.py | test_mutation.py |
| L4 | gaps.py | test_gaps.py |

All paths are under backend/app/pipeline or backend/tests/pipeline. Agents import contracts;
they do not change shared files, public schemas, executor, routers, frontend, fixture provenance,
or another agent's files. Contract changes return to the lead. Each component can start now against
the deterministic doubles. No Phase 2-5 implementations are included in this foundation.

L1 validates structured Gemini output and source mappings. L2 owns deterministic comparison.
L3 scores independent mutants only after a valid baseline and preserves candidate source.
L4 validates conservative proposed inputs and execution witnesses; surviving mutants indicate test
gaps, not demonstrated candidate defects. Candidate repair consumes budgets and invalidates prior
verification/mutation evidence. Human approval remains outside the engine.

Production integration still requires Rachana's initial-run trigger and single startup registration,
real Docker checks, and Vaishnavi's confirmation of excluded numeric/lexical edge semantics.
Those do not block independent component development using this restricted protocol.


## Validation record

44 automated foundation tests passed on Python 3.11.18 with Pydantic 2.14.4 and pytest 9.2.0.
Coverage includes all ten permitted initial cases and six rules, unsupported input rejection,
full transcript validation, source mapping, candidate/mutant hash checks, generated-test witness
requirements, atomic and concurrent budgets, mock provenance, structured Gemini validation,
RunStore model reuse, and preparation allowlisting/idempotence/overwrite refusal.
Own source files also passed compileall and Git whitespace checks. Pytest temporary files live
under ignored `.integration/pytest-tmp` because the existing system pytest temp directory is
not accessible in the sandbox. Pytest clears only that disposable test directory between runs.
No real Gemini requests, generated-code execution, Docker execution or evaluation experiments ran.

- [x] Public schemas imported from an unchanged pinned authoritative snapshot.
- [x] Nine required internal contracts and callable component interfaces available.
- [x] Loan protocol and conservative Decimal input domain defined.
- [x] Initial fixture and source-linked rule conversion validated.
- [x] Injectable, bounded deterministic doubles usable by all four components.
- [x] Ownership and production integration dependencies documented.
- [x] Contract suite passed on Python 3.11.

Pipeline tests now create required temporary parents and invoke allowlisted preparation before
collection, including in fresh checkouts. Manual preparation remains available but is not required
before core tests when the pinned Git dependency objects are present.
