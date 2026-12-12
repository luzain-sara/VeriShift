# Phase 8A infrastructure compatibility inspection

Source inspection is complete. Subsequent authorized Docker Desktop validation now reports
**9 real tests passed, zero skips/failures/errors**; see
[PHASE_8A_DOCKER_VALIDATION.md](PHASE_8A_DOCKER_VALIDATION.md) for the isolated checkout,
image builds, commands and artifacts. No merge, dependency repin, adapter implementation, sandbox
code copy or Gemini request was performed. Statements below about unexecuted tests describe the
initial source-inspection checkpoint; the subsequent nine-test Desktop result supersedes that status.

Requested revision: `41b831cd691041044ad442172ccb74afc21c4d6`.
Resolved full commit: `41b831cd691041044ad442172ccb74afc21c4d6c`.
Subject: Harden sandbox execution and isolate each batch case.
Comparison baseline: pinned backend `9d433f32ce60ae06fc10787b52a420db71a847e4`.
Core branch at inspection: `luzain/core-verification`, HEAD `3f1169f`.

Current follow-up: [PHASE_8A_COMPLETION.md](PHASE_8A_COMPLETION.md) records 207 passing core
tests, the semantic preparation pin refresh, and Ubuntu Linux-filesystem validation (7 pass,
2 permission failures, zero skips). No native Linux-host validation is claimed.

## Static compatibility findings

| Surface | Inspection result |
|---|---|
| backend/app/schemas.py | Executable AST identical; only batch-isolation comments changed |
| backend/app/reports.py | Byte content unchanged; strict public v1 report contracts preserved |
| pipeline_hooks.py, db.py, main.py, config.py | Byte content unchanged |
| routers/execute.py | Batch docstring updated; routing/dispatch behavior unchanged |
| backend/requirements.txt | Unchanged |
| frontend/src/api/types.ts | Unchanged |
| sandbox Dockerfiles | Unchanged, including Python 3.12 runtime |
| Core Executor | Remains injected ExecuteRequest + Budget -> ExecuteResponse; no marker/security logic added |

The unchanged main.py still initializes the database without registering the core pipeline. Initial
creation still needs the backend trigger described in PIPELINE_INTEGRATION.md. The production
RunStore/Executor adapters and PipelineService startup binding remain integration work.

Exact sandbox signatures at this commit:

```python
# backend/app/executor/sandbox.py:348
run_case(language: Language, source: str, case: TestCase,
         timeout: float | None = None, runner: Runner | None = None) -> ExecResult

# backend/app/executor/sandbox.py:403
run_cases(language: Language, source: str, cases: list[TestCase],
          timeout: float | None = None, runner: Runner | None = None) -> list[ExecResult]

# backend/app/executor/sandbox.py:443
run_batch(language: Language, source: str, cases: list[TestCase], *,
          case_timeout: float | None = None, compile_timeout: float | None = None,
          runner: Runner | None = None) -> BatchResult
```

All three argument lists, defaults and return annotations match the pinned baseline.
BatchResult at line 437 remains execution_mode: str, compile: CompileResult,
results: list[ExecResult]. Calls preserve requested case order. Injected fake runners are marked
mock; the actual subprocess.run runner is marked docker. Those labels are execution provenance,
not an assertion that real Docker has been validated.

## Execution topology and boundary implications

The new run_batch compiles COBOL once in a compile container, then starts a separate restricted
container for each case. Python has no compile step. Source is mounted read-only at /src; the
compiled artifact is mounted read-only at /build and copied to /tmp for execution. Each case has
its own writable /work directory. A whole batch holds one concurrency slot.

The core still dispatches isolated-mode requests by default. Batch optimization is not enabled by
this inspection. A future adapter must preserve request/response mode and normalize BatchResult
into the existing ExecuteResponse only for a batch request. No core model change is required.

Compile failure/timeout/infra failure before case execution is returned as matching per-case errors.
During a batch, finished cases are preserved when Docker fails, and remaining cases receive
infra_error. A timed-out case does not prevent later cases running. Existing core error, truncation,
provenance and budget handling can consume these states without parsing sandbox implementation details.

## Markers, timeouts and cleanup: sandbox-owned

Inspected implementation references (backend/app/executor/sandbox.py):

- _guard_script:85 and _split_markers:101 add/strip markers derived from each unique container name.
- _run_in_slot:252 stops containers on exceptional exits or absent finish markers.
- _read_outcome:268 distinguishes program and Docker failure without trusting program exit text.
- No start marker: infra_error immediately; no program execution is assumed.
- Start present but finish missing: Docker availability is checked directly. An available daemon
  yields a program failure; unavailable yields infrastructure failure.
- Both markers present: normal status classification preserves program return codes, including 125.
- Host deadline expiry determines timeout. Exit codes 124/137 alone are runtime errors before the
  deadline; compiler exits before the deadline are compile errors.
- The in-container guard is a host-death backstop, configured five seconds beyond the host limit.
  Cleanup, cancellation, kill/rm fallback and concurrency-slot lifetime stay inside the sandbox.

_safe_name:122 now rejects reserved program filenames and unsafe Windows/Linux names.
_write_source:333 separates read-only source from writable case files. _read_output:150 checks
lstat/fstat/file identity and rejects links/special files rather than following them.
These changes are inspected implementations, not independently reproduced security outcomes.

## Authoritative fake Docker helper

Inspected backend/tests/fakedocker.py:23:

```python
ran(cmd, rc=0, out=b"", err=b"", finished=True)
```

It returns subprocess.CompletedProcess with start/finish markers derived from cmd's --name.
finished=False omits the finish marker. The same file provides not_started and FakeBatchDocker;
the latter models compile/case containers, daemon checks and kill/rm calls. Future sandbox-level
integration tests must reuse these helpers from the inspected commit rather than handcraft markers.
Core ScriptedExecutor/ScriptedGemini and synthetic runtime doubles remain unchanged and intentionally
operate above this protocol. No fakerunner implementation was copied into the core pipeline.

## Test and documentation status

The commit message reports **363 passed, 10 skipped** with mocked Docker; this is an owner-reported
result, not a new local run. Its TEAM_HANDOFF.md still contains an older 92-pass summary and its
real-Docker descriptions list nine tests. Do not combine these historical numbers with the core's
176-test result or treat them as an authoritative combined run. A fresh combined run is required.
Inspected security-test coverage includes file safety, markers, timeout return codes, daemon
availability, cleanup exceptions, read-only mounts and per-case batch isolation.

No updated sandbox suite or combined adapter/hook suite was executed during this source-inspection
phase. No real Docker run was attempted. Static signature/schema compatibility is established;
runtime/adapter compatibility remains to be tested during Phase 8B.

## Remaining blockers and next integration checks

1. Compose the updated backend and core in an explicitly agreed integration workspace, then bind
   Rachana's validated RunStore and Executor adapters and the existing initial/edit triggers.
2. Run updated fake-Docker tests using ran(), core tests and combined adapter/hook tests. Confirm
   compile errors, mid-batch daemon failure, absent markers, truncation, timeouts and provenance.
3. The nine existing real-Docker tests now pass on Windows/Docker Desktop WSL 2, including writable
   mounts, UID 10001, compilation, deadlines and collection. Native Linux-host permissions remain
   untested. The commit's security docs still leave host disk growth through writable /work OPEN.
   A daemon restart that recovers before the probe is a documented residual classification gap.
4. Retain production job serialization/atomic claims and source/input consistency requirements;
   the per-process semaphore and core lock do not coordinate multiple backend worker processes.
5. Task C now pins the full inspected commit in the preparer. Its executable-AST comparison
   accepts compatible comments/newlines while preserving existing authoritative bytes; actual field,
   default, import, validator or encoding-semantic changes still reject before any write. Authoritative
   backend paths are no longer hidden by .gitignore. No public model definition was changed.
6. The successful live Gemini smoke has no saved generated source/structured payload. Its genuine
   API-generation metadata is recorded separately in LIVE_GEMINI_SMOKE_EVIDENCE.md. Runtime
   verification requires a retained candidate; no additional Gemini call is made here.
