# Workflow modernization: Phase 0 audit and draft shared contract

Audit of 28 December 2026, written before implementation. The implemented contract is [CONTRACT.md](CONTRACT.md). Based on `feature/m2-sprint` (`1c84c11`);
`v2/product-integration` is at `5a4eab6` and no branch contains both.

## 1. What exists

| Area | Today | Needed |
|---|---|---|
| JCL | No parsing. Mainframe routes only submit allowlisted JCL members. | Parser and workflow model |
| Import | `projects/ingest.py` accepts `.cbl .cob .cobol .cpy .copy` only | Add `.jcl`, and text data files |
| Program resolution | `projects/dependencies.py` expands copybooks into one source per program | Reuse, once per step |
| Execution | `executor/sandbox.py::run_case`: one program, one container, `files` in, `output_files` out, cwd `/work`, no network | Reuse, once per step |
| Run model | One `runs` row holds one program | New workflow tables; `runs` unchanged |
| Samples | `samples/banking` uses stdin and stdout, no datasets | New 3-job sample with file I/O |

The sandbox needs no change for sequential steps.

## 2. Constraints found in the current executor

1. **Return codes.** A nonzero exit gives `status=runtime_error`. The workflow layer must read
   `exit_code`: a program that started and exited with 4 is RC 4, not a failure. Timeout or a
   signal is an abend. Exit codes above 255 are not preserved.
2. **Datasets are text.** Outputs are decoded as UTF-8 with replacement. Packed or binary fields
   (COMP, COMP-3) would be corrupted. Version 1 accepts text datasets only and fails the step on
   truncated or undecodable output.
3. **Limits.** 16 output files, 1 MB each, 4 MB per step; 10 s per step by default.
4. **DD names.** Expected: `SELECT ... ASSIGN TO TXNIN` reads `/work/TXNIN`. Not yet verified
   against the sandbox image; this is the first test to run in CI (no Docker on the dev laptop).

## 3. Supported JCL subset, version 1

- `JOB`; `EXEC PGM=`; `DD` with `DSN=`, `DISP=(start,normal,abnormal)`, `DD *`, `SYSOUT=*`
- Temporary datasets (`&&NAME`, `DISP=PASS`), job scoped
- `COND=` on `EXEC` including `EVEN` and `ONLY`; `IF/THEN/ELSE/ENDIF` on RC
  (note: a step is **bypassed** when its COND test is true)

Blocked with file and line, never guessed: procedures and `INCLUDE`, symbolic parameters, GDG,
concatenation, utilities (SORT, IDCAMS, IEBGENER), DB2, CICS, IMS, VSAM.

## 4. Job order

JCL does not say that Job 2 runs after Job 1; a scheduler does. So the order comes from a
workflow manifest, `workflow.json`, and dataset producer/consumer links are checked against it.
A contradiction or a cycle blocks the workflow.

```json
{ "name": "eod", "jobs": [
  { "id": "VALIDATE", "jcl": "jcl/VALIDATE.jcl" },
  { "id": "POST", "jcl": "jcl/POST.jcl", "after": ["VALIDATE"], "max_rc": 4 } ] }
```

## 5. Shared API (draft)

| Route | Returns |
|---|---|
| `POST /api/projects/{id}/workflows` | plan: jobs, steps, datasets, edges, blocking issues |
| `POST /api/workflows/{id}/runs` | run; body `{implementation: "cobol" \| "python", target_version?, inputs}` |
| `GET /api/workflow-runs/{id}` | evidence below |

```json
{ "id": 7, "workflow_id": 2, "implementation": "cobol", "environment": "gnucobol-sandbox",
  "status": "completed", "plan_sha256": "…",
  "steps": [ {
    "job": "POST", "step": "STEP1", "program": "ACCTPOST",
    "state": "executed", "reason": null, "rc": 4, "duration_ms": 0,
    "source_sha256": "…", "image_id": "…", "stdout": "…", "stderr": "…",
    "inputs":  [ { "dd": "TXNIN", "dsn": "BANK.VALID", "sha256": "…", "from": "VALIDATE.STEP1" } ],
    "outputs": [ { "dd": "ACCTOUT", "dsn": "BANK.ACCOUNTS", "sha256": "…", "records": 0, "content": "…" } ]
  } ] }
```

- Step `state`: `executed`, `bypassed_cond`, `not_reached`, `abended`, `infra_error`.
- Run `status`: `completed`, `failed`, `incomplete`. A run with any step not run for an
  infrastructure reason is never `completed`.
- `environment` is `gnucobol-sandbox` here. It is **not** z/OS output and must not be shown as such.

## 6. Ownership

- **Rachana:** parser, plan, dataset store, orchestrator, these routes, sample fixtures.
- **Luzain:** Python translation per program, parity comparison over two workflow runs,
  first divergent step, repair, Studio.
  Contract: each Python program reads and writes files named by DD in its working directory and
  exits with the step's return code. The same orchestrator runs both implementations.
- **Vaishnavi:** retrieving JCL, programs, copybooks and data through Zowe; Connect and preview.

## 7. Sample fixture plan

End-of-day banking, text data, new COBOL:

1. `VALIDATE`: transactions → valid, rejected; RC 4 if any rejected
2. `POST`: valid + accounts → new accounts, journal
3. `REPORT`: journal → summary; bypassed unless `POST` RC ≤ 4

Cases: all valid; some rejected (RC 4 path); invalid header (RC 8, later jobs not reached);
one seeded Python defect in `POST` so parity fails and repair has real evidence.

## 8. Decisions needed

1. Baseline: Luzain to integrate `1c84c11` into `5a4eab6`. Parser and fixtures do not depend on it.
2. Is running through this orchestrator enough for the "modernized application", or must an
   exported Python runner also be delivered? (Vaishnavi's preview depends on the answer.)
3. Do the judges' real workflows use SORT or IDCAMS? If so, one of them joins the subset.
