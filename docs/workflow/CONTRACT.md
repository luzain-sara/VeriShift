# Workflow contract (version 1)

Backend: `backend/app/workflows/`, routes in `backend/app/routers/workflows.py`. Additive: the
single-program run routes are unchanged. Proposed; Luzain and Vaishnavi have not yet agreed it.

## Project assets

Import through the existing project routes. Accepted in addition to COBOL and copybooks: `.jcl`
files, `manifest.json`, and `.txt`/`.dat` data files inside a folder named `data`. (Folder upload
and Git import take them; the z/OSMF import route does not fetch JCL yet.)

## Manifest

Connect's `manifest.json`, `schema_version` "1" (its `MANIFEST.md` on `feature/connect-jobs`), used
as written. It is needed when there is more than one JCL file. The backend does not trust it:

- `jobs[].name`, step names, programs and datasets must match the JCL.
- `links` must be exactly the dataset hand-offs the JCL shows, and `order` must respect them.
- A non-empty `unresolved` blocks the workflow.
- `datasets` with `role: "input"` are the scenario inputs; their `file` is the default content.

Two **optional** fields are proposed, not yet agreed with Connect: `jobs[].max_rc` (the job runs
only if every job it depends on ended with at most this return code; default 0) and
`jobs[].after` (scheduler dependencies that no dataset shows).

## Supported JCL

- One `JOB` per file; `EXEC PGM=` with `COND=` (tests, `EVEN`, `ONLY`); `REGION`, `TIME` ignored.
- `DD` with `DSN=` and `DISP=`, temporary `&&NAME`, `DD *`, `SYSOUT=`; allocation parameters and
  `STEPLIB`/`JOBLIB` ignored. `NEW` = output, `MOD` = append, `OLD`/`SHR` = input only.
- Everything else blocks with file and line: procedures, `IF`, symbolics, GDG, members,
  concatenation, `PARM=`, utilities without COBOL source.

COBOL must name each file after its DD: `ASSIGN TO "TXNIN"` or `ASSIGN TO TXNIN` (a bare word
that is not a data item). Line sequential text only.

## Limits

20 jobs and 50 steps per workflow, one JCL file per job, 16 DDs per step. One run keeps at most
20 million characters of output and starts no new step after 10 minutes.

## Return codes

0, 4, 8, 12 and 16 are return codes. Any other exit code, or a Python traceback, is an abend.
## Dataset binding (both languages)

For every `DD` of a step that has a dataset, the program's environment holds `DD_<name>`, the path
of that dataset's file in the step's own `/work` folder. COBOL gets this through GnuCOBOL's file name
mapping (`ASSIGN TO CUSTIN`); Python reads the variable. **Always use the variable; do not rely on
the file name.** Each step is a new container, and each run has its own datasets seeded from the
inputs only, so the two lanes cannot see each other's files.

A modernized module is one file per program, standard library only, ending with `sys.exit(rc)`
(or finishing normally for RC 0). `SYSOUT` output is `print`. Text is UTF-8, one record per line,
`\n` endings; spaces and digits are passed through unchanged. A minimal module (`ACCTEXT`):

```python
import os

with open(os.environ["DD_CUSTIN"]) as src, open(os.environ["DD_ACCTOUT"], "w") as out:
    out.writelines(line for line in src if line[5:6] == "A")
```

## Routes

Authentication and rate limits are the same as for every other `/api` route.

### `GET /api/projects/{project_id}/workflow?snapshot_id=`

```json
{ "project_id": 1, "snapshot_id": 1, "supported": true, "programs": {"TXNVAL": "cbl/TXNVAL.cbl"},
  "plan": { "name": "…", "inputs": ["…"], "jobs": [ {
    "name": "VALIDATE", "after": [], "max_rc": 0, "path": "jcl/VALIDATE.jcl", "steps": [ {
      "name": "CHECK", "program": "TXNVAL", "cond": [], "even": false, "only": false, "line": 2,
      "dds": [ {"dd": "TXNIN", "dsn": "BANK.TXN.DAILY", "mode": "in", "disposition": "keep",
                "inline": null, "line": 3} ] } ] } ] },
  "issues": [ {"code": "missing_program", "message": "…", "path": "jcl/X.jcl", "line": 2} ] }
```

`plan.jobs` is in execution order.

### `POST /api/workflow-runs` → 202 `{ "id": 1, "status": "queued" }`

```json
{ "project_id": 1, "lane": "original", "inputs": { "DEMO.BANK.CUSTOMER": "…" } }
```

`inputs` is optional: each dataset given replaces the project's data file.

For `"lane": "modernized"` add exactly one of:

- `"candidate": { "plan": {…same shape as above…}, "modules": { "TXNVAL": "<python>" } }`
- `"candidate_run_id": 7` — the exact plan and modules of run 7 with new inputs (preview, or
  re-running a repaired candidate against every retained scenario)

The modernized plan is submitted and validated on its own; it must list the same input datasets.

### `GET /api/workflow-runs/{id}` (poll for progress)

```json
{ "id": 1, "project_id": 1, "snapshot_id": 1, "lane": "original", "status": "completed",
  "environment": "gnucobol-sandbox", "progress": {"done": 3, "total": 3},
  "plan": {…}, "plan_sha256": "…", "modules": {…}, "candidate_sha256": null,
  "inputs": {…}, "inputs_sha256": "…",
  "steps": [ { "job": "POST", "step": "UPDATE", "program": "ACCTUPD", "state": "succeeded",
    "reason": null, "rc": 4, "exit_code": 4, "duration_ms": 0, "stdout": "…", "stderr": "…",
    "execution_mode": "docker", "image_id": "sha256:…", "runtime_version": "…", "source_sha256": "…",
    "inputs": [ {"dd": "VALID", "dsn": "BANK.TXN.VALID", "sha256": "…", "from": "VALIDATE.CHECK"} ],
    "outputs": [ {"dd": "LEDGER", "dsn": "BANK.LEDGER", "sha256": "…", "content": "…"} ] } ],
  "datasets": { "BANK.REPORT": {"content": "…", "sha256": "…", "from": "REPORT.RECON"} },
  "error_code": null, "created_at": "…", "finished_at": "…" }
```

- Run `status`: `queued`, `running`, `completed`, `failed`, `incomplete` (infrastructure or
  restart; never treat as passed or failed behaviour).
- Step `state`: `succeeded`, `skipped_condition`, `not_reached`, `compile_error`, `abended`,
  `timeout`, `missing_output`, `invalid_output`, `infra_error`.
- `datasets` holds what is left at the end of the workflow, including the scenario inputs.
- `steps` is in actual execution order.
- Each run is a new, unchanged record, identified by `snapshot_id`, `plan_sha256`,
  `candidate_sha256` and `inputs_sha256`.
- Workflow runs carry **no approval**: they neither read nor change reviews, and no client may show
  one as approved. A `completed` run can contain `skipped_condition` steps; show them as not run.
- With `candidate_run_id` and no `snapshot_id`, the earlier run's snapshot is used.

`GET /api/projects/{project_id}/workflow-runs` lists ids, lanes, statuses and hashes.

### Errors (`detail.code`)

`unsupported_workflow` (with `issues`), `invalid_candidate`, `candidate_not_found`,
`input_mismatch`, `invalid_inputs`, `inputs_too_large`, `candidate_too_large`,
`workflow_queue_full`.

## Environment labels

`gnucobol-sandbox` results come from GnuCOBOL in Docker. They are **not** z/OS results.
`execution_mode: "mock"` means the step did not run in the sandbox. A preview run is not a
mainframe deployment.

## Shared sample

`extension/samples/bank-batch` (Connect's). Tests accept it when present; CI fetches it at a pinned
commit. It has no conditional execution, so return-code paths are covered by the small two-job
fixture in `backend/tests/workflow_fixture.py`. The Python programs in that file are
**hand-written** test references, not AI output.
