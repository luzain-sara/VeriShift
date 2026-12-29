# VeriShift API Integration Reference

The shapes in this document come from the implemented code: `backend/app/schemas.py`, `backend/app/reports.py`
and `backend/app/routers/*.py`. The machine-readable source of truth is [`openapi.json`](openapi.json), exported from the app.
It is also served live at `http://localhost:8000/docs`.
If this document and the code disagree, the code wins. Regenerate `openapi.json` with:

```sh
cd backend && .venv/Scripts/python -c "import json; from app.main import app; open('../docs/openapi.json','w').write(json.dumps(app.openapi(), indent=2))"
```

Base URL: `http://localhost:8000`. The Vite dev server proxies `/api` from `http://localhost:5173`.
All bodies are JSON in UTF-8 (unpaired surrogates, `NaN` and infinite numbers are refused with
`422 invalid_body`). Client authors: see [v2/INTEGRATION_GUIDE.md](v2/INTEGRATION_GUIDE.md). Errors use
FastAPI's `{"detail": ...}`. `detail` is a string for 404, 409 and handler-raised 422s,
and a list of validation errors for schema 422s.

---

## 1. Health

### `GET /api/health` → 200
```json
{"status": "ok", "docker": {"available": false, "detail": "'docker' not found on PATH"}}
```
`docker.available` is the result of `docker info`. It does **not** check that the sandbox images exist.

---

## 2. Execution

### `POST /api/execute`
Request (`ExecuteRequest`):
```jsonc
{
  "language": "cobol",              // "cobol" | "python"
  "source": "...",                  // ≤ 500 000 chars
  "test_cases": [                   // 1..500 items (TestCase)
    {
      "id": "TC1",                  // required
      "stdin": "1200.00\n0.1000\n", // default ""
      "files": {"ACCOUNTS.DAT": "..."},   // input files: plain names only, default {}
      "output_files": ["REPORT.DAT"],     // files to read back, ≤ 16 per case, default []
      "origin": "initial",          // optional: "initial" | "heldout" | "generated" | "manual"
      "rule_ids": ["R1"],           // optional, default []
      "description": "..."          // optional
    }
  ],
  "timeout_seconds": 10,            // optional, 0 < t ≤ 60; default 10 (per case)
  "mode": "isolated"                // optional: "isolated" (default) | "batch"
}
```
Response 200 (`ExecuteResponse`):
```jsonc
{
  "language": "cobol",
  "mode": "isolated",               // echoes the mode used
  "compile": null,                  // batch only: {"status": "ok|compile_error|timeout|infra_error|not_applicable", "stderr": "", "duration_ms": 0}
  "results": [                      // same order as test_cases (ExecResult)
    {
      "test_case_id": "TC1",
      "status": "ok",               // "ok" | "runtime_error" | "compile_error" | "timeout" | "infra_error"
      "exit_code": 0,               // null if the process never ran or was killed
      "stdout": "...",              // ≤ 1 000 000 bytes (UTF-8, invalid bytes replaced)
      "stderr": "...",
      "output_files": {"REPORT.DAT": "..."},  // only files that exist; per-file and per-case aggregate limits
      "duration_ms": 41,
      "truncated": false,           // true if stdout, stderr or ANY output file hit a limit
      "execution_mode": "docker",   // "docker" = real runner attempted; "mock" = fake runner (tests)
      "image_id": "sha256:...",     // optional; the immutable image the program ran in
      "runtime_version": "Python 3.12.16",  // optional; asked of the image itself, never of the program
      "attempts": 1                 // optional; 0 nothing tried, 1 first attempt, 2 retried once
    }
  ]
}
```
**How to read the status:**
- `infra_error` means **nothing ran**. Causes: Docker missing, image missing, sandbox busy, an unsafe file name, or too many output files.
  `execution_mode` still says `"docker"` because that is the runner that was *attempted*. The UI shows "not executed".
- `compile_error` comes from COBOL only. In isolated mode it is exit code 97 from the wrapper; in batch mode it comes from `compile.status`.
- A program that exits non-zero gives `runtime_error`, with `exit_code` set.
- `timeout`: the host deadline passed and the container was stopped (both modes). In batch mode each case has its own deadline.

Errors:
- `422` when the worst-case duration is above 600 s.
  `detail = "request could take up to 660s, above the 600s limit; lower timeout_seconds or split the test cases"`.
  - Worst case for isolated mode = `n × timeout`.
  - Worst case for batch mode = `60 + n × timeout + 10`.
- `422` for schema violations (unknown language, empty `test_cases`, `timeout_seconds` > 60).

---

## 3. Runs

`Run` (the response of every run endpoint that returns a run):
```jsonc
{
  "id": 1,
  "name": "interest calc",
  "status": "pending",              // "pending" | "running" | "completed" | "failed"
  "created_at": "2026-12-12T09:12:01.123456Z",
  "cobol_source": "...",
  "python_source": "..." ,          // or null
  "business_rules": [ {...} ],      // or null; free-form dicts (convention: {"id","description","cobol_lines":[start,end]})
  "test_cases": [ TestCase ],       // or null
  "unsupported_constructs": [ {...} ],  // or null; convention {"construct","line","note"}
  "verification": {...},            // or null; typed if it carries "schema_version": "1"
  "mutation": {...},                // or null; typed if it carries "schema_version": "1"
  "evidence": {...},                // or null; typed if it carries "schema_version": "1"
  "progress": {                     // or null
    "stage": "mutation_testing",    // ≤ 64 chars, a free label set by the pipeline
    "completed": 3, "total": 10,    // optional, ≥ 0
    "message": "M3",                // ≤ 500 chars
    "updated_at": "2026-12-12T09:13:04Z"  // always set by the server
  }
}
```

### `POST /api/runs` → 201 `Run`
```json
{"name": "x", "cobol_source": "...", "python_source": null, "business_rules": null,
 "test_cases": null, "unsupported_constructs": null}
```
Only `name` and `cobol_source` are required. New runs start as `pending`.
In v2, `project_id` + `snapshot_id` + `module_path` may replace `cobol_source` (section 6).

### `GET /api/runs` → 200 `Run[]` (newest first; unchanged legacy shape, includes the source code)
### `GET /api/runs/{id}` → 200 `Run` | 404

### `PATCH /api/runs/{id}` → 200 `Run` | 404 | 409 | 422
This is the pipeline's write endpoint. Every field is optional, and only the fields you send are changed:
```json
{"status": "running", "python_source": "...", "business_rules": [...], "test_cases": [...],
 "unsupported_constructs": [...], "progress": {...}, "verification": {...}, "mutation": {...}, "evidence": {...}}
```
Rules:
- **Status transitions.** Re-sending the same status is always allowed; anything else not listed returns 409
  `"invalid status transition running -> pending"`.

  | from | allowed to |
  |---|---|
  | pending | running, completed, failed |
  | running | completed, failed |
  | completed | running, pending |
  | failed | running, pending |

- **Typed reports.**
  - If `verification`, `mutation` or `evidence` contains `"schema_version": "1"`, it is validated strictly (section 5).
    A failure returns 422 `"invalid verification report: ..."`.
  - Without `schema_version` the payload is stored unchanged (legacy).
  - Any other `schema_version` value returns 422.
- **Input edits while running are refused.** Changing `python_source` or `test_cases` while the run is `running` returns 409
  `"cannot change the Python candidate or test cases while the run is running; wait for it to finish"`. Sending the stored value
  again is not a change. The in-process pipeline writes through its own store, which this check does not apply to.
- **Input edits that make the reports stale.** Suppose `python_source` or `test_cases` changes (compared by content) **and** the
  run is not `running` **and** the same request carries no `verification`, `mutation` or `evidence`. Then the server:
  - clears all three reports,
  - sets `status = "pending"` and `progress = {"stage": "queued", ...}`,
  - adds a review row `{reviewer: "verishift", decision: "needs_changes", target: "system:inputs-changed"}`, after which earlier
    decisions are no longer current (see the export's `latest_human_decision`),
  - calls the registered reverification hooks. A run without Python is translated first, so adding test cases to a run created
    without them starts it.
- **Validation (422).** `status: null`; `python_source` over 500,000 characters; more than 500 test cases or duplicate test case ids.
  `POST /api/runs` also rejects an empty or blank `name` (max 200 characters) and empty or blank `cobol_source` (max 500,000).
  Rows stored before these rules are still returned unchanged.
- **Run ids** outside 1 … 2^63−1 return 422 on every `/api/runs/{id}` route.

### `POST /api/runs/{id}/candidate` → 200 | 404 | 409 | 422
A human edit, which is the UI's **Edit** action.
```json
{"python_source": "...", "editor": "rachana", "comment": "optional"}
```
Response:
```jsonc
{"run": Run, "reverification": "queued"}   // or "no_pipeline_registered"
```
Effects:
- Saves the source, clears the verification, mutation and evidence reports, and sets `status = pending` and `progress.stage = "queued"`.
- Inserts a review `{decision: "needs_changes", target: "candidate", reviewer: editor}`.
- Schedules the registered reverification hooks.
- Returns 409 while the run is `running`.

### `POST /api/runs/{id}/translate` → 202 | 404 | 409 | 503

Retries or starts translation of a run without a candidate. See [v2/API_V2.md](v2/API_V2.md).

### `POST /api/runs/{id}/reverify` → 202 | 404 | 409 | 422 | 503
Body `{"expected_candidate_sha256"}`. Runs the current candidate and stored tests again; no model is used.
See `docs/v2/API_V2.md`, "Re-verification and evidence revisions".

### `GET /api/runs/{id}/progress` → 200
```json
{"run_id": 1, "status": "running", "progress": {"stage": "...", "completed": 3, "total": 10, "message": "...", "updated_at": "..."}}
```
Lightweight; the UI polls it every 1.5 s while `status == "running"`.

### `GET /api/runs/{id}/evidence` → 200
```jsonc
{
  "run_id": 1,
  "status": "completed",
  "candidate_sha256": "5444d3...",      // sha256 of the CURRENT python_source (UTF-8), or null
  "evidence": {...} , "verification": {...}, "mutation": {...},   // as stored (may be null)
  "execution_modes": ["mock"],          // configured sandbox stamped on the stored reports; NOT proof of execution
  "execution": {                        // observed execution of the current candidate
    "status": "mock",                   // "real_sandbox" | "mock" | "not_run" (no vouched execution)
    "configured_mode": "mock",          // "docker" | "mock" | null
    "coverage": "complete",             // "none" | "partial" | "complete"
    "cases_total": 2, "cases_executed": 2,
    "verification": {"total": 2, "matched": 2, "mismatched": 0, "errored": 0}, "failing_cases": []
  },
  "trust": {"server_generated": true, "approval_eligible": false, "approval_blockers": ["..."]},
  "stale": true,
  "stale_reasons": ["evidence was produced for a different candidate"]
}
```
A report is stale when its `candidate_sha256` differs from the current source's hash.
**Line endings count:** CRLF and LF give different hashes. The editor always stores LF.

**`trust`** is derived by the server on every read; nothing a client sends can set it. It is returned by
`GET /evidence` and in export `evidence_view`, not by `GET /api/runs/{id}`.
```json
"trust": {"server_generated": true, "approval_eligible": false,
          "approval_blockers": ["Not every test case matched: ..."]}
```
- `server_generated`: this server's pipeline published the stored evidence and nothing has overwritten it since.
  It says where the evidence came from, **not** that verification passed.
- `approval_eligible`: an approval naming the current candidate would be accepted now.
- `approval_blockers`: why not; empty when eligible.

When `server_generated` is false the findings are still returned in full, but `execution` reports `not_run` /
`cases_executed: 0`. `execution_modes` and each report's own `execution_mode` are still returned as stored. This includes reports sent with `PATCH` and
runs verified before evidence was sealed (verify those again). Only `trust` and `execution` should drive a
"real execution" label.

**Approvals made before sealing are retired, not erased.** The first start of a database that predates evidence
sealing adds one review to each run whose latest decision was `approve`: reviewer `verishift`, decision
`needs_changes`, comment "Approved before evidence was sealed; verify again". The original review rows are not
updated or deleted and stay in the history. Verify the run again, then record a new approval.

### `GET /api/runs/{id}/export` → 200, downloadable JSON
The response has the header `Content-Disposition: attachment; filename="verishift-run-{id}.json"`.
```jsonc
{
  "export_schema_version": "1",
  "exported_at": "2026-12-12T09:14:00+00:00",
  "notice": "Reports marked execution_mode='mock' were NOT produced by real sandbox execution.",  // or null;
                                        // also says when no program ran or only some cases did
  "run": Run,
  "evidence_view": { /* same as GET /evidence */ },
  "reviews": [ Review ],
  "latest_human_decision": "approve"    // or null
}
```
`latest_human_decision` is the latest decision made since the inputs last changed (the last `system:inputs-changed` review),
or null if there is none. Earlier decisions stay in `reviews`.

### Reviews
- `POST /api/runs/{id}/reviews` → 201 `Review` | 404 | **409** | 422
  ```json
  {"reviewer": "name (1..100)", "decision": "approve", "comment": "", "target": "candidate",
   "expected_candidate_sha256": "64 lowercase hex characters",
   "expected_evidence_revision": "trust.evidence_revision as read"}
  ```
  **Evidence revision:** `expected_evidence_revision` is also **required to approve** (missing → 422, different →
  409 `"stale: ..."`). Send the `trust.evidence_revision` of the evidence that was shown. See `docs/v2/API_V2.md`.
  `decision` is `"approve"`, `"reject"` or `"needs_changes"`. `target` is optional, by convention `"candidate"`, `"rule:R3"`, `"test:TC12"` or `"mutant:M7"`.
  **Candidate hash:** `expected_candidate_sha256` is the SHA-256 (UTF-8, lowercase hex) of the candidate the reviewer
  inspected: `candidate_sha256` from `GET /evidence`, read together with what was shown. It is **required to approve**:
  missing or `null` → **422**. A hash that is not the current candidate's → **409** `"stale: ..."`, for any decision
  that sends one. It is optional for `reject` and `needs_changes`. The hash check, the guard below and the insert are
  one transaction. On 409, reload and show the new candidate before asking again. The hash covers the candidate only,
  not the test suite.

  **Approve guard:** `decision: "approve"` is accepted only when all of these hold, else **409**
  `"cannot approve: the run is not ready for review (<reasons>)"`:
  - the run is `completed`;
  - its evidence was published by this server's pipeline and nothing has overwritten it since. Reports sent with
    `PATCH` are stored and shown, but can never be approved;
  - the evidence belongs to the current source, candidate and test suite;
  - every test case matched, under `execution_mode: "docker"`, with every required output file written;
  - no generated test showed the candidate differing from COBOL.

  Surviving mutants do not block. The check and the insert happen in one `BEGIN IMMEDIATE` transaction.
  An approval is shown as current (`latest_human_decision`) only while it would still be accepted.
  Runs verified before this rule must be verified again before they can be approved.

  **Mock results** cannot be approved.

  `reject` and `needs_changes` are not subject to this guard. The `target` prefix `system:` is reserved for the server (422).
- `GET /api/runs/{id}/reviews` → 200 `Review[]`, oldest first.

`Review = {id, run_id, reviewer, decision, comment, target, created_at}`

How the UI buttons map to decisions:
| Button | Decision |
|---|---|
| Accept | `approve` with `expected_candidate_sha256` and `expected_evidence_revision` (disabled with a reason in the UI unless the run looks ready; the server decides, and a 409 is shown as an error) |
| Reject | `reject` (comment required) |
| Edit | `POST /candidate`, which records `needs_changes` |

---

## 4. Pipeline hook (in-process, not HTTP)

```python
from app.pipeline_hooks import register_reverify
register_reverify(lambda run_id: ...)   # called as a FastAPI background task after the response is sent
```
`app/pipeline_runtime/` registers the real pipeline at startup when `GEMINI_MODEL` and `GEMINI_API_KEY` are set in the
backend's environment and `backend/requirements-core.txt` is installed. Otherwise it logs a warning and no pipeline is registered.

- **New run with test cases:** `POST /api/runs` queues it, and the response has `progress.stage = "queued"`. With `python_source: null`
  the COBOL is translated by Gemini first; with a candidate, that candidate is verified. Runs without test cases are only stored. Adding test cases with PATCH queues them; saving a candidate on a run that still has no test cases marks it `failed` with a message saying so.
- **One job at a time.** Jobs run in order on one worker thread. Several requests for the same waiting run become one job.
- **One backend process per database.** Several processes would each recover and run the same jobs.
- **Inputs changed during a run:** the API refuses such a PATCH (409). As a safety net, if the inputs change anyway (for example a
  write straight to the database, or an edit in the instant before the pipeline marks the run `running`), the running job's
  results are discarded at its next write, the run returns to `queued`, and it is verified again with the new inputs.
- **Restart:** runs left `running` are marked `failed`; runs still `queued` are queued again. If the pipeline is not configured, queued runs are
  marked `failed` with a message saying so. Edit the candidate to queue a failed run again.

---

## 5. Typed reports (`schema_version: "1"`, `backend/app/reports.py`)

Unknown fields are rejected in every model. All hashes are 64 lowercase hex characters (sha256).

```jsonc
// VerificationReport
{
  "schema_version": "1", "execution_mode": "docker",            // "docker" | "mock"
  "cobol_sha256": "...", "candidate_sha256": "...",
  "policy": {"exact": true, "allowed_normalizations": []},       // allowed: "strip_trailing_spaces", "crlf_to_lf"
  "total": 3, "matched": 2, "mismatched": 1, "errored": 0,
  "cases": [{
    "test_case_id": "TC3", "origin": "heldout",                  // initial | heldout | generated | manual
    "verdict": "mismatch",       // match | mismatch | cobol_error | python_error | infra_error | truncated | unavailable (legacy output)
    "cobol": ExecResult, "python": ExecResult,
    "diffs": [{"channel": "stdout", "line": 1, "expected": "      -0.00", "actual": "       0.00"}],
    "normalizations_applied": []
  }]
}
// MutationReport
{
  "schema_version": "1", "execution_mode": "docker", "candidate_sha256": "...",
  "total": 3, "killed": 1, "survived": 2, "timeout": 0, "invalid": 0, "suspected_equivalent": 0,
  "score": 0.3333333333,          // = killed / (total - invalid), or null when that is 0
  "mutants": [{"id": "M1", "operator": "ROR", "rule_ids": ["R2"], "line": 8, "col": 89,
               "description": "bal > 0 -> bal >= 0", "source_sha256": "...",
               "status": "survived",   // killed | survived | timeout | invalid | suspected_equivalent
               "killed_by": []}]
}
// EvidenceReport
{
  "schema_version": "1", "run_id": 1, "execution_mode": "docker", "candidate_sha256": "...",
  "verification": VerificationReport | null, "mutation": MutationReport | null,
  "generated_tests": [{"id": "GT1", "target_mutant_ids": ["M1"], "rule_ids": ["R2"], "case": TestCase,
                       "cobol_status": "ok", "kills_target": true, "accepted": true, "reason": "..."}],
  "repairs": [{"iteration": 1, "candidate_sha256": "...", "reason": "...", "total": 3, "matched": 3, "mismatched": 0}],
  "unsupported_constructs": [{"construct": "EXEC SQL", "line": 12, "note": ""}],
  "limitations": ["..."],
  "final_decision": null          // must be null; only humans decide
}
```
Rules the server enforces:
- **Verification:**
  - `total == len(cases)` and `matched + mismatched + errored == total`, and `matched` equals the number of `match` verdicts.
  - A `mismatch` needs at least one diff; a `match` must have no diffs.
  - A `match` is impossible if either side is `truncated`, is `timeout`, `infra_error` or `compile_error`, or the two sides have different statuses.
  - `normalizations_applied` must be a subset of `policy.allowed_normalizations`.
- **Mutation:**
  - The counts must agree with the mutant statuses, and `score` must follow the formula.
  - A killed mutant must list `killed_by`; any other status must not.
  - `completeness` (optional) states what was not evaluated; `null` means not recorded, never complete. See
    `docs/v2/API_V2.md`.
- **Mutant classification** (how the pipeline fills the report):
  - `killed`: at least one test showed a confirmed difference. It stays killed even if another test failed to run; `killed_by` lists only the differing tests.
  - `invalid`: the mutant did not compile, or failed at run time with no confirmed difference. A crash is not counted as a kill.
  - `timeout`: stays in the denominator and is never counted as killed.
  - `survived`: every test ran and matched.
  - Mutants hit by an infrastructure failure or truncated output (inconclusive), and mutants never executed (untested), are **not** in `mutants` or `total`.
- **Partial analysis:** `score` covers only the mutants in the report, so do not show it as complete without reading `limitations`. Whenever `mutation` is present, the first entry starts with `Mutation analysis:` or `PARTIAL mutation analysis:` and gives `planned`, `evaluated`, `killed`, `survived`, `timeout`, `invalid_compile`, `invalid_runtime`, `inconclusive`, `untested` and `not_rescored`. A partial run also ends `progress.message` with `Mutation analysis is partial.`
- **Generated tests:** a test cannot be `accepted` unless `cobol_status == "ok"`.
- **Evidence:** the `verification` and `mutation` sub-reports must have the same `candidate_sha256` and `execution_mode` as the evidence itself.

---

## 6. v2: projects and run insights

Behaviour, bodies and error codes: [v2/API_V2.md](v2/API_V2.md).

- `POST /api/projects`
- `GET /api/projects`
- `GET /api/projects/{project_id}`
- `POST /api/projects/{project_id}/import`
- `POST /api/projects/{project_id}/import-git`
- `POST /api/projects/{project_id}/import-zosmf`
- `GET /api/mainframe/status`
- `POST /api/mainframe/test`
- `GET /api/mainframe/datasets`
- `GET /api/mainframe/datasets/{dataset}/members`
- `GET /api/mainframe/datasets/{dataset}/members/{member}`
- `GET /api/mainframe/datasets/{dataset}/content`
- `GET /api/mainframe/datasets/{dataset}/members/{member}/content`
- `GET /api/projects/{project_id}/data-artifacts`
- `GET /api/projects/{project_id}/data-artifacts/{artifact_id}`
- `GET /api/mainframe/capabilities`
- `GET /api/mainframe/uss`
- `GET /api/mainframe/uss/file`
- `POST /api/runs/{run_id}/deployments`
- `GET /api/runs/{run_id}/deployments`
- `GET /api/deployments/{deployment_id}`
- `POST /api/deployments/{deployment_id}/approve`
- `POST /api/deployments/{deployment_id}/verify`
- `POST /api/deployments/{deployment_id}/executions`
- `POST /api/mainframe/jobs`
- `GET /api/mainframe/jobs`
- `GET /api/mainframe/jobs/{job_id}`
- `POST /api/mainframe/jobs/{job_id}/refresh`
- `GET /api/projects/{project_id}/workflow`
- `POST /api/projects/{project_id}/workflow-modernizations`
- `POST /api/workflow-runs`
- `GET /api/workflow-runs/{run_id}`
- `GET /api/projects/{project_id}/workflow-runs`
- `GET /api/workflow-runs/{run_id}/parity`
- `POST /api/workflow-runs/{run_id}/repair`
- `GET /api/workflow-runs/{run_id}/judgement`
- `GET /api/workflow-runs/{run_id}/review`
- `POST /api/workflow-runs/{run_id}/reviews`
- `POST /api/workflow-runs/{run_id}/edit`
- `GET /api/projects/{project_id}/files`
- `GET /api/projects/{project_id}/files/content`
- `GET /api/projects/{project_id}/dependencies`
- `GET /api/projects/{project_id}/rules`
- `GET /api/projects/{project_id}/graph`
- `POST /api/projects/{project_id}/checkpoints`
- `GET /api/projects/{project_id}/checkpoints`
- `GET /api/projects/{project_id}/checkpoints/{checkpoint_id}`
- `POST /api/projects/{project_id}/checkpoints/{checkpoint_id}/restore`
- `GET /api/runs/{id}/versions`
- `GET /api/runs/{id}/ai-usage`
- `POST /api/runs/{id}/cancel`
- `POST /api/runs/{id}/reverify`
- `POST /api/runs/{id}/versions/{version}/restore`
- `GET /api/runs/{id}/rules`
- `POST /api/runs/{id}/rules/{rule_id}/contract`
- `POST /api/runs/{id}/contract-proposals`
- `GET /api/runs/{id}/extracted-rules`
- `GET /api/runs/{id}/test-proposals`
- `GET /api/runs/{id}/repair-proposals`
- `POST /api/runs/{id}/repair-proposals`
- `POST /api/runs/{id}/repair-proposals/{proposal_id}/apply`
- `POST /api/runs/{id}/repair-proposals/{proposal_id}/reject`
- `POST /api/runs/{id}/repair-proposals/{proposal_id}/cancel`
