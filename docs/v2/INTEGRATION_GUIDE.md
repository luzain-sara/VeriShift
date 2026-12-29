# VeriShift API integration guide (Studio and VS Code extension)

One page for client authors. It says which calls to make, in what order, and what the client must show and
send. Field-level schemas are in [`../openapi.json`](../openapi.json) (also live at `/docs`), longer
explanations in [API_V2.md](API_V2.md) and [`../API_INTEGRATION.md`](../API_INTEGRATION.md), and example
responses in [fixtures/](fixtures/). Fixtures are development-only: an execution result in them is a mock, or a record that nothing ran.

**Not validated yet:** real Docker execution of the v2 flows, live Gemini, and a real mainframe. See
[HANDOFF.md](HANDOFF.md).

## 1. Connecting

Base URL `http://localhost:8000`. The server has two access modes.

| Server has | Client must | Refused with |
|---|---|---|
| no `VERISHIFT_API_TOKEN` (default) | call from the same machine with a `localhost`, `127.0.0.1` or `[::1]` Host. A state-changing request with an `Origin` header needs a local origin or one in `VERISHIFT_CORS_ORIGINS` | `403 forbidden_client`, `forbidden_host`, `forbidden_origin` |
| `VERISHIFT_API_TOKEN` set | send `Authorization: Bearer <token>` on everything except `/api/health` and the API documentation | `401 unauthorized` |

- **Studio** uses the Vite proxy on `http://localhost:5173`, which needs no configuration in local mode. Studio
  sends no token, so it does not work against a server that requires one.
- **Deployment lives in the VS Code extension, not in Studio.** Studio covers import to approval and export. The
  deployment endpoints below are called by the extension, so Studio has no deployment screens. After changing Studio,
  run `python tools/studio_e2e.py` (needs Docker and `pip install playwright`) to check the workflow in a real browser.
- **VS Code extension:** make requests from the extension host (Node), not from a webview. A webview request
  carries a `vscode-webview://` origin and is refused. Keep a token in VS Code's secret storage, not in
  settings. Over Remote SSH or containers, forward the port so the request still arrives on `localhost`.
- The token is one shared secret, not user accounts. `reviewer` and `editor` names are self-declared.

## 2. Conventions

- JSON in UTF-8. A body that is not UTF-8, or that holds an unpaired surrogate, `NaN` or an infinite number,
  is refused with `422 invalid_body`.
- Ids are integers. Timestamps are ISO 8601 UTC.
- A **candidate SHA** is the SHA-256 (hex) of the UTF-8 bytes of `python_source`. Read it from
  `GET /api/runs/{run_id}/evidence` (`candidate_sha256`) or `GET /api/runs/{run_id}/versions`.
- Errors are `{"detail": ...}`:

| Where | `detail` |
|---|---|
| v2 routes | `{"code": "...", "message": "...", ...}`. Switch on `code` |
| v1 run routes | a string, for example `"run not found"` or `"stale: ..."` |
| request-schema errors | FastAPI's list of `{loc, msg, type}` |
| refusals before routing | `{"code", "message"}`: `unauthorized`, `forbidden_*`, `request_too_large`, `invalid_body` |

The OpenAPI entry of each route lists the codes it can answer.

## 3. Endpoints

### Runs (v1, unchanged)

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | liveness and whether Docker answers (not whether the images exist) |
| `POST /api/execute` | run one source against test cases in the sandbox |
| `POST /api/runs` | create a run from pasted source or a project module |
| `GET /api/runs` | all runs, newest first, with sources and reports (not paginated) |
| `GET /api/runs/{run_id}` | one run |
| `PATCH /api/runs/{run_id}` | replace inputs or store reports. No SHA check: the last write wins |
| `POST /api/runs/{run_id}/candidate` | a person's edit of the Python |
| `GET /api/runs/{run_id}/progress` | poll while the pipeline works |
| `GET /api/runs/{run_id}/evidence` | reports, candidate SHA, execution modes, staleness |
| `GET /api/runs/{run_id}/export` | full record with provenance |
| `POST /api/runs/{run_id}/reviews` | record a human decision |
| `GET /api/runs/{run_id}/reviews` | decision history |

### Projects and repository intelligence

| Endpoint | Purpose |
|---|---|
| `POST /api/projects` | create a project |
| `GET /api/projects` | list projects |
| `GET /api/projects/{project_id}` | its snapshots and runs |
| `POST /api/projects/{project_id}/import` | upload a file set as an immutable snapshot |
| `POST /api/projects/{project_id}/import-git` | snapshot a public GitHub repository |
| `POST /api/projects/{project_id}/import-zosmf` | snapshot z/OS dataset members |
| `GET /api/projects/{project_id}/files` | files of a snapshot, with origins |
| `GET /api/projects/{project_id}/files/content` | one file (`?path=`) |
| `GET /api/projects/{project_id}/dependencies` | COPY and CALL references; `?module_path=` says whether it can be modernized |
| `GET /api/projects/{project_id}/graph` | call graph, cycles, suggested order |
| `GET /api/projects/{project_id}/rules` | rules parsed from one module |

`snapshot_id` is an optional query parameter on the read routes (default: newest).

### Rules, tests, repair, versions, checkpoints

| Endpoint | Purpose |
|---|---|
| `GET /api/runs/{run_id}/rules` | the run's rules, traced to files, checked against contracts |
| `GET /api/runs/{run_id}/extracted-rules` | rules parsed from the run's COBOL |
| `POST /api/runs/{run_id}/rules/{rule_id}/contract` | a person states what a rule requires |
| `POST /api/runs/{run_id}/contract-proposals` | untrusted Gemini suggestions |
| `GET /api/runs/{run_id}/test-proposals` | inputs worth adding |
| `GET /api/runs/{run_id}/repair-proposals` | repair attempts and their outcomes |
| `POST /api/runs/{run_id}/repair-proposals` | ask for a repair |
| `POST /api/runs/{run_id}/repair-proposals/{proposal_id}/apply` | accept it as a new version |
| `POST /api/runs/{run_id}/repair-proposals/{proposal_id}/reject` | refuse it |
| `POST /api/runs/{run_id}/repair-proposals/{proposal_id}/cancel` | stop waiting for one |
| `GET /api/runs/{run_id}/versions` | every candidate text |
| `GET /api/runs/{run_id}/ai-usage` | what each Gemini request used |
| `POST /api/runs/{run_id}/cancel` | stop a queued or running modernization |
| `POST /api/runs/{run_id}/reverify` | run the current candidate and tests again, without Gemini |
| `POST /api/runs/{run_id}/translate` | translate a run that has no candidate yet, or retry a failed translation |
| `POST /api/runs/{run_id}/versions/{version}/restore` | make an earlier one current |
| `POST /api/projects/{project_id}/checkpoints` | record each run's candidate |
| `GET /api/projects/{project_id}/checkpoints` | list checkpoints |
| `GET /api/projects/{project_id}/checkpoints/{checkpoint_id}` | one, compared with now |
| `POST /api/projects/{project_id}/checkpoints/{checkpoint_id}/restore` | restore it |

### Mainframe (optional)

| Endpoint | Purpose |
|---|---|
| `GET /api/mainframe/status` | is a profile configured (no connection made) |
| `POST /api/mainframe/test` | connect and authenticate |
| `GET /api/mainframe/datasets` | allowed datasets |
| `GET /api/mainframe/datasets/{dataset}/members` | members of one |
| `GET /api/mainframe/datasets/{dataset}/members/{member}` | text of one member; stores nothing |
| `GET /api/mainframe/datasets/{dataset}/content` | bytes of a sequential dataset ([contract](DATASET_CONTENT.md)) |
| `GET /api/mainframe/datasets/{dataset}/members/{member}/content` | bytes of one member ([contract](DATASET_CONTENT.md)) |
| `GET /api/projects/{project_id}/data-artifacts` | imported data artifacts |
| `GET /api/projects/{project_id}/data-artifacts/{artifact_id}` | one artifact with its bytes |

These four are reads; the default provider calls z/OSMF REST directly and `zowe` goes through the adapter ([ZOWE.md](ZOWE.md)).

### Deployment, remote runs and jobs (Zowe provider only)

Workflow and payloads: [MAINFRAME_ROUNDTRIP.md](MAINFRAME_ROUNDTRIP.md).

| Endpoint | Purpose |
|---|---|
| `GET /api/mainframe/capabilities` | is deployment, remote Python or JCL submission configured |
| `GET /api/mainframe/uss` | list a folder under the USS root |
| `GET /api/mainframe/uss/file` | text of one file under the USS root |
| `POST /api/runs/{run_id}/deployments` | plan a deployment (uploads nothing) |
| `GET /api/runs/{run_id}/deployments` | a run's deployment records |
| `GET /api/deployments/{deployment_id}` | one record |
| `POST /api/deployments/{deployment_id}/approve` | explicit approval: upload and read back |
| `POST /api/deployments/{deployment_id}/verify` | check the deployed file again |
| `POST /api/deployments/{deployment_id}/executions` | run one verified test case on z/OS |
| `POST /api/mainframe/jobs` | submit an allowlisted JCL member |
| `GET /api/mainframe/jobs` | job records, newest first |
| `GET /api/mainframe/jobs/{job_id}` | one job |
| `POST /api/mainframe/jobs/{job_id}/refresh` | poll; collect spool and parity when ended |
| `GET /api/projects/{project_id}/workflow` | JCL workflow plan and blocking issues ([details](../workflow/API.md)) |
| `POST /api/projects/{project_id}/workflow-modernizations` | translate the workflow with Gemini, then preview it |
| `POST /api/workflow-runs` | run the original or a Python workflow candidate |
| `GET /api/workflow-runs/{run_id}` | status, per-step evidence and datasets |
| `GET /api/projects/{project_id}/workflow-runs` | run records |
| `GET /api/workflow-runs/{run_id}/parity` | compare a Python run with its COBOL run ([details](WORKFLOW_LIFECYCLE_API.md)) |
| `POST /api/workflow-runs/{run_id}/repair` | repair the first divergent module as a new child run (calls Gemini) |
| `GET /api/workflow-runs/{run_id}/judgement` | the repaired candidate on every retained scenario; not an approval |
| `GET /api/workflow-runs/{run_id}/review` | whether a workflow candidate can be accepted, and its decisions |
| `POST /api/workflow-runs/{run_id}/reviews` | a person accepts or rejects the candidate |
| `POST /api/workflow-runs/{run_id}/edit` | store edited modules as a new, unverified candidate |

## 4. Workflows

### 4.1 Modernize a module from a project

1. `POST /api/projects` `{"name"}`
2. `POST /api/projects/{project_id}/import` `{"files": [{"path", "content"}]}` → `snapshot.id`.
   All files are stored or none; show `detail.issues` when refused.
3. `GET /api/projects/{project_id}/dependencies?module_path=X.cbl` → show `module.issues`; offer to run
   only when `module.supported`.
4. `POST /api/runs` `{"name", "project_id", "snapshot_id", "module_path", "test_cases"}`.
   `422 unsupported_dependency` means no run was created.
5. Poll (4.2), show the evidence (4.3), let a person decide (4.4).

A single file works the v1 way: `POST /api/runs` with `cobol_source`.

### 4.2 Progress

Poll `GET /api/runs/{run_id}/progress` every second or two until `status` is `completed` or `failed`.
`progress.stage` and `progress.message` are display text; do not branch on them.

If the server has no Gemini configuration, a new run stays `pending` and is never translated or verified.
Responses that start verification say `"reverification": "no_pipeline_registered"` then. Show that; do not
spin forever. `POST /api/runs/{run_id}/cancel` stops a queued or running run, and `POST .../reverify` works
without Gemini.

### 4.3 Execution: show what ran, not what was configured

**`execution_mode` does not mean something ran.** It names the sandbox that was configured, and it is stamped
before any program starts. A run on a machine without Docker still says `"docker"` in its reports.

| Configured (not evidence of execution) | Where |
|---|---|
| `verification.execution_mode`, `mutation.execution_mode`, `evidence.execution_mode` | run and evidence reports |
| `execution_modes` (list) | `GET .../evidence`, export `evidence_view` |
| `results[].execution_mode` | `POST /api/execute` |

**Observed** execution of the current candidate is the `execution` object: `GET .../evidence` → `execution`,
export → `evidence_view.execution` and `provenance.execution`.

| Field | Values |
|---|---|
| `status` | `real_sandbox`, `mock`, or `not_run` when no program ran (whatever was configured) or the evidence is not vouched for (`trust.server_generated` false) |
| `configured_mode` | `docker`, `mock`, or `null` without current evidence |
| `coverage` | `none`, `partial`, `complete` (every case ran on both sides) |
| `cases_total`, `cases_executed` | `cases_executed` counts cases where the COBOL and the Python both ran |
| `verification`, `failing_cases` | counts and failed verdicts, kept even when nothing ran |

Badge rule: show real execution only for `status: real_sandbox`; show it as incomplete unless
`coverage: complete`; show "not executed" for `not_run`; show `mock` as proving nothing. A side counts as run when
its status is `ok`, `runtime_error` or `timeout`, never for `compile_error` or `infra_error`, nor for a Python file that
does not parse. A program that ran
may still have failed: read `verification` too.

These fields are `null` unless something ran: `execution_mode` in `.../rules`, `.../extracted-rules`,
`.../test-proposals` and checkpoint entries, and `verification_after.execution_mode` of a repair proposal.
Treat `null` as "nothing ran", never as a default mode.

| Fixture | Shows |
|---|---|
| `evidence_nothing_executed` | configured `docker`, observed `not_run`, coverage `none` |
| `progress_nothing_executed` | the failed run's message |
| `rules_nothing_executed`, `test_proposals_nothing_executed` | `execution_mode: null` |
| `evidence_incomplete_mock` | coverage `partial`, 1 of 2 cases |
| `repair_not_executed_mock`, `repair_incomplete_mock` | those two `verification_after` statuses |
| `repair_stale_candidate`, `edit_stale_candidate`, `review_stale` | the three shapes of a stale-candidate `409` |

One limit: a `timeout` is taken from the sandbox, which does not yet confirm that the program had started, so a
hung Docker daemon would count as execution (open item, sandbox owner).

Review objects carry no mode. **The API refuses approval of mock evidence**, so show the mode beside the
approve button.

### 4.4 Review

`POST /api/runs/{run_id}/reviews` `{"reviewer", "decision", "comment"?, "expected_candidate_sha256"?, "expected_evidence_revision"?}`.
`decision` is `approve`, `reject` or `needs_changes`. `approve` is refused (409) unless the run is completed,
every case matched in real Docker execution, and the evidence is the server's own for this candidate and suite.
An approval stops being current when the candidate, the test suite or the stored results change.

`expected_candidate_sha256` is **required to approve** (`422` if missing or `null`) and optional for `reject` and
`needs_changes`. `expected_evidence_revision` is also required to approve: send the `trust.evidence_revision`
of the evidence that was shown (`422` if missing, `409` if it changed).

`GET .../evidence` and export `evidence_view` carry a server-derived `trust` object:
`{"server_generated", "approval_eligible", "approval_blockers", "evidence_revision"}`. Show the blockers beside a disabled approve
button. `server_generated` does not mean verification passed. When it is false, show the findings but do not label
them as real sandbox execution: `execution_modes` and every report's `execution_mode` are returned as stored, so
only `trust` and `execution` should drive that label.

### 4.5 Which calls need the candidate SHA

| Call | SHA | If it changed |
|---|---|---|
| create repair, apply repair | required (`expected_candidate_sha256`) | `409 stale_candidate` |
| restore a version | required | `409 stale_candidate` |
| restore a checkpoint | required per run that differs (`expected_candidate_sha256s`) | `409 stale_candidate`, nothing restored |
| approve | required (`expected_candidate_sha256`, `expected_evidence_revision`) | `409`, string detail `stale: ...` (`422` if missing) |
| reject, needs_changes, candidate edit | **optional, send it** | `409`, string detail `stale: ...` |
| `PATCH` run | not supported | last write wins |

Without it on a rejection or an edit, a client can act on a candidate its user never saw. The value is
`candidate_sha256` from `GET .../evidence`, read together with what the user is shown; on `409`, reload and show
the new candidate before asking again. Never re-read the hash just to retry the same decision.

### 4.6 Repair

1. Needs a `completed` or `failed` run whose current evidence shows a mismatch or a Python error.
2. `POST .../repair-proposals` `{"expected_candidate_sha256", "background": true}` → `202`,
   `status: "generating"`. Without `background` the call blocks until Gemini answers and returns `201`.
3. Poll `GET .../repair-proposals` until the status leaves `generating`:
   `proposed` (show `diff`, `reason`, `uncertainties`), `failed` (`error_code`), `stale` or `cancelled`.
4. A person applies or rejects. Applying creates a new, **unverified** candidate version and requests
   verification; `verification_after` then goes from `pending` to `executed`, `incomplete` (some cases did not
   run) or `not_executed` (nothing ran). Only `executed` with no mismatch or error shows the repair worked.

There is no percentage for a repair: only the status. Cancelling does not recall the Gemini request; its
answer is discarded and the attempt still counts (2 per candidate by default). A server restart marks a
generating proposal `failed` (`interrupted`).

### 4.7 Versions and checkpoints

Restoring makes the old text a **new** version: evidence is cleared, verification is requested again and an
earlier approval does not come back.

Limitations of checkpoint restore, to show the user:

- It restores Python candidates only. **Test suites are not restored** (`suite_changed` lists which moved on).
- Reports and decisions are not restored.
- Runs created after the checkpoint are left alone (`runs_created_since`).
- A run that had no candidate at the checkpoint is skipped (`skipped`).
- All differing runs are restored or none: one running run or one stale SHA refuses the request.

### 4.8 AI usage availability

`GET /api/runs/{id}/ai-usage` and `GET /api/runs/{id}/export` send the header `X-AI-Usage-Status`. A saved export keeps it
as one line of `provenance.limitations`: `AI usage status at export: <value>. Missing usage does not mean zero tokens
or zero cost.` The header is not declared in `openapi.json` yet.

| Value | Meaning |
|---|---|
| `recorded` | no usage record is known to be missing or waiting |
| `pending` | some records wait in a file beside the database; a later read, job or restart stores them |
| `unavailable` | some records could not be kept anywhere and are lost |

- With `pending` or `unavailable` the listed calls are incomplete. An empty list, a `null` value or a missing record
  never means zero tokens or zero cost.
- `recorded` is not a completeness proof: calls of a job still running are not listed yet; calls of a process killed
  during a job are lost without trace; and `unavailable` is remembered only until the backend restarts.
- A pending file that cannot be read stays `pending` and is logged by the backend.
- Exports saved before this line existed lack it: treat their usage availability as unknown.
- Browsers: the header is in `Access-Control-Expose-Headers` for the configured origins only. Node clients such as
  Connect read it from the response directly.

## 5. Limits

| What | Limit |
|---|---|
| request body | 16,000,000 bytes (`413 request_too_large`) |
| run source, candidate | 500,000 characters; 500 test cases |
| import | 200 files, 500,000 bytes each, 2,000,000 in total |
| GitHub import | 20,000,000 byte archive, 10,000 entries, 60 s, 2 at a time (`429 import_busy`) |
| mainframe | 200 members per import, 120 s; listings cut at 500 with `truncated: true` |
| dependencies and graph | 5,000 edges, 500 issues, 10 candidates per reference listed; `*_total` give the full counts. Programs beyond the analysis budget are `supported: false`, reason `analysis_budget` |
| rules, test proposals, repair attempts | 2,000 rules, 30 proposals, 2 attempts per candidate |

`GET /api/runs` and `GET .../versions` grow with use and are not paginated.
