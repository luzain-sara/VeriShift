# VeriShift — Architecture & Integration Contracts (v0.1, draft)

Status legend: ✅ implemented & tested · 🧪 implemented, untested against real Docker · 📝 proposed

## Folder structure
```
VeriShift/
  backend/                 FastAPI app (owner: Rachana)
    app/
      main.py config.py db.py schemas.py
      executor/sandbox.py  Docker sandbox runner        🧪
      routers/             health, execute, runs/reviews ✅
      pipeline/            📝 Luzain's modules plug in here (gemini, rules, modernize, verify, mutate)
    tests/
  sandbox/                 Dockerfiles for execution images 🧪
    cobol/  python/  build.sh
  frontend/                📝 React + TS + Vite + Monaco
  datasets/                📝 Vaishnavi: COBOL module, test datasets, defect variants
  samples/                 hello.cbl / hello.py smoke programs
  docs/
```

## Docker architecture
- The **backend runs on the host** and holds the Gemini key (`GEMINI_API_KEY` in backend env only).
- The backend starts **one short-lived container per test case** via the `docker` CLI:
  `--network none --cap-drop ALL --security-opt no-new-privileges --read-only
   --tmpfs /tmp --memory 256m --cpus 1 --pids-limit 64 --user 10001`, wall-clock timeout + `docker kill`.
- **No env vars are passed in**, so containers cannot see API keys.
- Images: `verishift-cobol` (debian + gnucobol), `verishift-python` (python:3.12-slim, stdlib only).
- COBOL: tries free format, then fixed format; compile failure → exit 97 → `compile_error`.

## API contracts (current)
| Method | Path | Purpose |
|---|---|---|
| GET | /api/health | API + Docker availability |
| POST | /api/execute | Run source vs test cases in sandbox |
| POST/GET | /api/runs | Create / list modernization runs |
| GET/PATCH | /api/runs/{id} | Get run / store pipeline results |
| POST/GET | /api/runs/{id}/reviews | Human review decisions |

`POST /api/execute`
```json
{"language":"cobol|python","source":"...","timeout_seconds":10,
 "test_cases":[{"id":"TC1","stdin":"...","files":{"in.dat":"..."},"output_files":["out.dat"]}]}
```
→ `{"language":..., "results":[{"test_case_id","status":"ok|runtime_error|compile_error|timeout|infra_error",
"exit_code","stdout","stderr","output_files":{},"duration_ms"}]}`

`PATCH /api/runs/{id}` accepts any of: `status`, `python_source`, `business_rules` (list),
`verification` (object), `mutation` (object). The report objects are stored as JSON as-is.

## 📝 Proposed shared schemas (NEED AGREEMENT before the dashboard is built on them)
```jsonc
// business_rules: list of
{"id":"R1","description":"Interest = balance * rate / 12","cobol_ref":"PARA-CALC-INT L120-135"}
// verification
{"total":40,"passed":38,"failed":2,
 "cases":[{"test_case_id":"TC1","match":true,"cobol_stdout":"...","python_stdout":"...","diff":null}]}
// mutation
{"total":25,"killed":20,"survived":5,"score":0.8,
 "mutants":[{"id":"M1","operator":"ROR","location":"calc.py:42","status":"killed|survived","killed_by":["TC3"]}],
 "generated_tests":[{"id":"GT1","reason":"kills M7", "stdin":"..."}]}
```

## Frontend component structure 📝
```
src/
  api/client.ts types.ts          (types mirror backend/app/schemas.py)
  pages/RunsList, RunDetail
  components/
    CodeCompare        Monaco diff/side-by-side: COBOL vs Python
    RulesPanel         extracted business rules
    VerificationTable  per-test-case pass/fail + diff viewer
    MutationSummary    score, killed/survived, mutant list
    ReviewPanel        approve / reject / needs_changes per run or target
  mocks/               mock fixtures for early dev only
```

## Integration dependencies
- **Luzain**: call `app.executor.sandbox.run_cases(language, source, cases)` directly (in-process),
  or `POST /api/execute`. Never exec generated Python yourself. Persist outputs via `PATCH /api/runs/{id}`.
  Agree the verification/mutation JSON above. Mutants are just Python sources → run each through the sandbox.
- **Vaishnavi**: need the COBOL module's I/O style (ACCEPT/DISPLAY vs files, fixed vs free format,
  file names) and datasets in the `TestCase` shape (`stdin` and/or `files` + `output_files`).


---
# v1 contract extension (implemented 2026-12-12)

All changes are **additive**; every pre-v1 request/response still works (covered by tests).

## Execution
- `ExecResult` + `truncated: bool`, `execution_mode: "docker" | "mock"` (stamped by the executor;
  any non-real runner = `mock`). A `docker` result with status `infra_error` means **nothing ran**.
- `POST /api/execute` + optional `mode: "isolated" (default) | "batch"`; response + `mode`, `compile`.
- `sandbox.run_batch(language, source, cases, case_timeout=, compile_timeout=) -> BatchResult{execution_mode, compile, results}`.
  Batch mode compiles COBOL once, then executes each test case in its own isolated container.
  All containers have the same restrictions as isolated mode. The host clock enforces the compile and per-case timeouts, then `docker kill`.
- Limits: `max_concurrent_containers=2` (semaphore, 30 s queue -> `infra_error`),
  `max_request_seconds=600` worst-case per request (isolated: n x timeout; batch: compile + n x timeout + 10) -> 422.

## Runs
- New optional fields: `test_cases`, `unsupported_constructs`, `progress`, `evidence`. Old DBs are migrated on startup (`ALTER TABLE ADD COLUMN`).
- Status transitions (409 otherwise): pending->running|completed|failed; running->completed|failed;
  completed|failed->running|pending; same status always allowed.
- `GET /api/runs/{id}/progress` -> `{run_id, status, progress}`; the UI polls it every 1.5 s while running.
  `progress = {stage, completed, total, message, updated_at}`; stage labels belong to the pipeline.
- `GET /api/runs/{id}/evidence` -> reports + `candidate_sha256` of the current Python + `stale` flags + `execution_modes`.
- `GET /api/runs/{id}/export` -> downloadable JSON (run, evidence view, reviews, latest human decision, mock notice).
- Candidate edits:
  - `POST /api/runs/{id}/candidate {python_source, editor, comment}` (the UI's **Edit**): clears verification/mutation/evidence,
    status -> pending, records a `needs_changes` review, requests reverification. 409 while running.
  - `PATCH python_source` while NOT running and without new reports in the same request also clears stale reports.
    While running (the pipeline doing repair) it is accepted, and `/evidence` flags any mismatching reports as stale.
  - Reverification goes through `app/pipeline_hooks.register_reverify(fn)`. With no handler the API answers
    `"reverification": "no_pipeline_registered"`.

## Reports (`backend/app/reports.py`, schema_version "1")
`VerificationReport`, `CaseComparison`, `OutputDiff`, `ComparisonPolicy`, `MutationReport`, `Mutant`,
`GeneratedTest`, `RepairAttempt`, `UnsupportedConstruct`, `EvidenceReport`. Payloads carrying
`schema_version: "1"` are validated strictly on PATCH (422 on error); payloads without it are stored as legacy dicts.
Enforced invariants: counts agree with items; `mismatch` needs a diff; truncated output can't be `match`;
normalizations must be allowed by policy; score = killed/(total-invalid) or null; killed mutants list killers;
generated tests can't be accepted unless COBOL ran ok; evidence sub-reports refer to the same candidate and mode;
`final_decision` is always null (only humans decide).

## Frontend (`frontend/`)
React 19 + TS + Vite + Monaco (bundled locally, no CDN). Pages: runs list/create (upload or paste COBOL),
run workspace (COBOL read-only + Python editor, rules, sandbox execution of shared test cases, progress),
verification, mutation (+ generated tests), evidence & review (Accept=approve / Edit / Reject), JSON export.
`#/sample` renders **SAMPLE** fixtures generated from the real Pydantic models
(`backend/scripts/export_sample_fixtures.py`) under a banner; mock-mode reports always carry a MOCK badge.

## v2 additions

`app/projects/` (ingestion, dependency expansion, snapshot storage) sits in front of the unchanged run
pipeline: a project run stores the expanded source plus a line map to the snapshot files. `app/governance.py`
records candidate versions and binds decisions to them; `app/repair.py` and `app/routers/insights.py` add
proposals that never change a run without a person. Details: [v2/API_V2.md](v2/API_V2.md).
