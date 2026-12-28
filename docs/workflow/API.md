# Workflow parser, runner and API (Member 2)

This page is the one public HTTP reference for workflows (schemas: `docs/openapi.json`). The types are
in [docs/v2/WORKFLOW_CONTRACT.md](../v2/WORKFLOW_CONTRACT.md) with
`backend/app/pipeline/workflow_contracts.py`. This page only adds what it leaves open.

| Piece | Where |
|---|---|
| Parser: `intake(files)` -> `PreparedWorkflow`, default inputs, problems | `backend/app/workflows/graph.py` |
| `WorkflowRunner`: `run_workflow(candidate, scenario, side, budget=...)` | `backend/app/workflows/execution.py` |
| Python submitted as plain modules -> `WorkflowCandidate` | `workflows/runner.py::candidate_of` |

## Project upload

COBOL, copybooks, `.jcl`, `manifest.json`, and `.txt`/`.dat` files inside a folder named `data`
(folder upload and Git import; z/OSMF import does not fetch JCL yet).

## manifest.json (Connect, `schema_version` "1")

Used as written and checked against the JCL: names, programs, datasets, `links` and `order` must
match, and `unresolved` must be empty. `datasets` with `role: "input"` are external; their `file` is
the default content. Optional extras, not yet agreed with Connect: `jobs[].max_rc` (becomes
`max_return_code`) and `jobs[].after` (a `declared` dependency). Without a manifest the order comes
from dataset use, marked `inferred`.

## Datasets in a program

Each step runs in its own container, in `/work`. Every bound file is there **under its DD name**, so
Python uses `open("CUSTIN")`, as the translation prompt says. `DD_<name>=/work/<name>` is also set,
which is how GnuCOBOL resolves `ASSIGN TO CUSTIN`. A `stdin` binding arrives on stdin; end with
`sys.exit(RETURN-CODE)`.

```python
with open("CUSTIN") as src, open("ACCTOUT", "w") as out:
    out.writelines(line for line in src if line[5:6] == "A")
```

`ASSIGN TO "CUSTIN"` (quoted) is rejected by `prepare`.

## Routes, in the order a client uses them

| Step | Route |
|---|---|
| 1. create a project | `POST /api/projects` `{"name": "bank"}` (201, `id`) |
| 2. upload `snapshot.json` | `POST /api/projects/{id}/import` `{"files": [{"path": p, "content": text}, ...]}` (201): one entry per `path: text` pair |
| 3. check the workflow | `GET /api/projects/{id}/workflow`: `supported`, `problems`, `issues`, `graph`, `plan`, `programs`, `input_datasets`, `default_datasets` |
| 4. modernize | `POST /api/projects/{id}/workflow-modernizations` (202) |
| 5. poll | `GET /api/workflow-runs/{id}` until `status` is not `queued` or `running` |
| 6. run the original | `POST /api/workflow-runs` `{"project_id": 1, "side": "cobol"}` (202) |
| 7. preview a candidate | `POST /api/workflow-runs` with `candidate_run_id` (202) |
| 8. list runs and candidates | `GET /api/projects/{id}/workflow-runs` |

The plan is in step 3 (and in every run's `candidate.plan`); a `WorkflowExecution` is the run's
`execution`; individual job results are its `steps` (`job`, `step`).

### Modernize

```json
POST /api/projects/1/workflow-modernizations
{ "datasets": {"DEMO.IN": "001\n002\n"}, "scenario_id": "preview" }

202
{ "id": 1, "candidate_run_id": 1, "status": "queued", "stage": "queued", "snapshot_id": 1, "duplicate": false }
```

All fields are optional: `snapshot_id` (default: newest), `datasets` (default: the project's data
files), `scenario_id`. The run translates every program (`stage: "translating"`), stores the
candidate, then executes its Python on the datasets (`"executing"`, then `"finished"`). An identical
request while one is queued or running returns that run with `duplicate: true`. Translations of
unchanged source are reused in the same backend process (`modules[].reused`).

A candidate exists when `has_candidate` is true, even if its preview then failed. A failed
generation has `has_candidate: false`, `candidate_sha256: null`, `error_code` and `problems`, and
cannot be executed:

| `status` | `error_code` |
|---|---|
| `failed` (unusable answer) | `translation_rejected`, `candidate_syntax`, `candidate_protocol`, `candidate_dependency`, `candidate_datasets`, `source_mapping`, `invalid_response`, `token_overrun` |
| `incomplete` (retry later) | `gemini_auth`, `gemini_quota`, `gemini_transient`, `gemini_request_failed`, `gemini_unavailable`, `budget_exceeded`, `internal_error`, `interrupted` (backend restarted) |

### Preview, verification and repair

```json
POST /api/workflow-runs
{ "project_id": 1, "side": "python", "candidate_run_id": 1, "datasets": {"DEMO.IN": "007\n"} }

202
{ "id": 2, "status": "queued", "candidate_sha256": "62024fb3...e26ae", "ignored": [] }
```

`candidate_run_id` executes exactly that run's stored candidate on its snapshot, with no model call.
Other ways to give Python: `modules` (`{program: source}`) or `candidate` (a `WorkflowCandidate`;
plan and hashes are verified). Add `parent_run_id` to record which run a repair replaces.
`side: "cobol"` needs none of them. Runs are never rewritten. `origin` is `generated` (made by the
modernize route, and kept when reused), `submitted` (supplied by the caller) or `original` (COBOL).

### A finished run (shortened)

```json
{ "id": 1, "project_id": 1, "snapshot_id": 1, "side": "python", "lane": "modernized",
  "status": "completed", "stage": "finished", "origin": "generated", "parent_run_id": null,
  "has_candidate": true, "candidate_sha256": "62024fb3...e26ae", "error_code": null, "problems": null,
  "progress": {"done": 2, "total": 2},
  "steps": [{"step_id": "FILTER.RUN", "job": "FILTER", "step": "RUN", "program": "FILTER",
             "status": "completed", "state": "succeeded", "reason": null, "return_code": 0, "rc": 0,
             "stdout": "", "stderr": "", "outputs": {"NUMOUT": "001\n002\n"}, "duration_ms": 0,
             "truncated": false, "execution_mode": "mock"}],
  "datasets": {"DEMO.OUT": {"content": "00003\n", "sha256": "818fefa8...af6a", "from": "TOTAL.RUN"}},
  "environment": "python-sandbox" }
```

Also returned: `candidate` (`WorkflowCandidate`), `modules`, `scenario`, `execution`
(`WorkflowExecution`), `ai_calls` (model usage of a generation).

## Status names

`status` of a step is the contract's and is what parity uses. `state` and `reason` are added for
clients of the first workflow API; they appear on the run's `steps`, not inside `execution`.

| What happened | `status` | `state` | `reason` |
|---|---|---|---|
| ran | `completed` | `succeeded` | |
| `COND` false | `bypassed` | `skipped_condition` | `condition_false` |
| job left out: earlier job above its return code | `bypassed` | `skipped_condition` | `job_condition` |
| left out after an abend (or `ONLY` without one) | `bypassed` | `not_reached` | `after_abend` |
| input missing | `not_executed` | `not_reached` | `missing_input` |
| earlier step or job did not finish | `not_executed` | `not_reached` | `dependency_not_finished` |
| output or execution limit | `not_executed` | `not_reached` | `run_limit` |
| ran but did not write a file its JCL creates | `completed` | `missing_output` | `missing_output` |
| wrote a file that is not UTF-8 | `completed` | `invalid_output` | `invalid_output` |
| runtime failure, timeout, compile, sandbox | `abended`, `timeout`, `compile_error`, `infra_error` | same | |

Run `status`: `completed` only if every step completed (with its outputs) or was bypassed;
`incomplete` if the sandbox or the model service failed; otherwise `failed`. A non-zero
`return_code` of a completed step is not a failure.

## Compatibility with the first workflow API

| Old | Now |
|---|---|
| `lane: "original" \| "modernized"` | accepted for `side: "cobol" \| "python"`; responses have both |
| `inputs` | accepted for `datasets` |
| `candidate: {plan, modules: {program: source}}` | `modules` are used; the plan is the backend's (`ignored: ["candidate.plan"]`) |

Two names that disagree are refused (`conflicting_fields`). Responses add back `lane`,
`environment`, `modules`, `datasets`, and per step `job`, `step`, `program`, `state`, `reason`, `rc`.
**Not restored:** a step's `outputs` is `{DD: content}` (was a list), and the analysis `plan` is the
contract's `WorkflowPlan` (`steps`), not a list of jobs.

## Errors

`detail.code`: `unsupported_workflow` (422, with `problems`: unresolved or unsupported JCL, COBOL or
data), `invalid_inputs`, `conflicting_fields`, `invalid_request`, `invalid_candidate` (422),
`candidate_not_found`, `project_not_found`, `snapshot_not_found`, `workflow_run_not_found` (404),
`candidate_not_ready` (409), `inputs_too_large`, `candidate_too_large` (413),
`workflow_queue_full`, `rate_limited` (429), `gemini_unavailable` (503: not configured).

Runs carry **no approval** and never read or change reviews. Docker results here are GnuCOBOL, not
z/OS; `execution_mode: "mock"` did not run in the sandbox. Parity is computed by
`pipeline/workflow_parity.py` (intelligence), not by these routes.

Limits: 16 jobs, 50 steps, 12 programs; 20 million characters of output per run; 600 s budget per run;
one model budget per program.

## Demonstration sample

Connect's `extension/samples/bank-batch` (fetched by CI at a pinned commit). The Python versions in
`backend/tests/workflow_fixture.py` are **hand-written** test references, not AI output.
