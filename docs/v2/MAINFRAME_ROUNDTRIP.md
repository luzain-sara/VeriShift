# Mainframe round trip: audit, plan and API contract

Branch `feature/engine`. Audience: Member 1 and Member 3.

## Audit (start of this work, commit `ade5b6a`)

| Requirement | Already present | Gap closed here |
|---|---|---|
| Repository conversion, dependencies | snapshots, copybook resolution, dependency graph, Git and dataset import | dataset import can fetch only the copybooks a program references |
| Rule traceability, behavioural parity | line-mapped rules, contracts, differential verification | parity check for a run on the mainframe |
| Differential testing, mutation | yes | no change |
| Evidence tied to versions | COBOL, candidate and suite digests | deployments and jobs carry the same digests |
| Zowe adapter | read-only datasets and members | USS and job operations |
| Dataset and copybook retrieval | yes | referenced copybooks |
| USS browsing, deployment, integrity, records | no | new |
| JCL submission, job results, remote Python | no | new |

## Rules

- Only the `zowe` provider writes or submits. The direct `zosmf` connector stays read-only.
- Writes happen only in new folders under one configured USS folder. Datasets are never written, so COBOL
  source cannot be overwritten. An existing deployment folder is never reused.
- No client sends JCL or shell text. The adapter builds the Python job from a fixed template, or submits a
  dataset member named on its allowlist.
- A deployment is planned first and uploads nothing until a second request approves it with `confirm: true`.
- Deployable means: run completed, latest human decision `approve`, real sandbox execution of every case,
  no mismatch and no error. Mock evidence is refused.

## API contract

All errors are `{"detail": {"code", "message"}}`. Names in `requested_by` and `approver` are self-declared:
the backend has one shared token and no user accounts.

| Method and path | Body | Answer |
|---|---|---|
| `GET /api/mainframe/capabilities` | | `{provider, deploy, run_python, uss_root, jcl_members, problem}` |
| `GET /api/mainframe/uss?path=` | | `{path, entries: [{name, type, size}], truncated}` |
| `POST /api/runs/{run_id}/deployments` | `{expected_candidate_sha256, requested_by}` | 201 Deployment, `planned` |
| `GET /api/runs/{run_id}/deployments` | | `[Deployment]` |
| `GET /api/deployments/{id}` | | Deployment |
| `POST /api/deployments/{id}/approve` | `{approver, expected_candidate_sha256, confirm: true}` | Deployment, `deployed` or `integrity_failed` |
| `POST /api/deployments/{id}/verify` | | Deployment with a fresh `integrity` result |
| `POST /api/deployments/{id}/executions` | `{test_case_id, requested_by, confirm: true}` | 201 Job |
| `POST /api/mainframe/jobs` | `{member: "HLQ.JCL(NAME)", requested_by, confirm: true}` | 201 Job |
| `GET /api/mainframe/jobs`, `GET /api/mainframe/jobs/{id}` | | `[Job]`, Job |
| `POST /api/mainframe/jobs/{id}/refresh` | | Job; collects output once the job has ended |
| `POST /api/projects/{id}/import-zosmf` | new field `resolve_copybooks: true` | copybook sources act as libraries |

**Deployment:** `id, run_id, snapshot_id, status, cobol_sha256, candidate_sha256, suite_sha256,
evidence_sha256, directory, files[{name, sha256, size}], requested_by, approved_by, error_code, created_at,
decided_at, current`. `status`: `planned`, `deploying`, `deployed`, `integrity_failed`, `failed`.
`current: false` means the run's candidate or suite has changed since.

**Job:** `id, kind (python|jcl_member), deployment_id, test_case_id, member, jobname, jobid, status, retcode,
spool[{stepname, ddname, content, truncated}], parity, requested_by, error_code, created_at, finished_at`.
`status`: `submitting`, `submitted`, `active`, `finished`, `failed`.
`parity` (Python jobs): `{verdict: match|mismatch|error, channels: [...], diffs: [...]}` against the COBOL
output recorded in the deployment's evidence.

## Setup

Nothing below has run against a real mainframe. Start from [ZOWE.md](ZOWE.md), then add to the **adapter**
environment:

| Variable | Meaning |
|---|---|
| `ZOWE_ADAPTER_USS_ROOT` | existing, short USS folder for deployments; without it nothing is written |
| `ZOWE_ADAPTER_PYTHON` | full path of `python3` on z/OS; without it no Python job is submitted |
| `ZOWE_ADAPTER_JOB_ACCOUNT`, `_JOB_CLASS` (`A`), `_JOB_MSGCLASS` (`H`) | job card |
| `ZOWE_ADAPTER_ALLOWED_JCL` | `HLQ.JCL(NAME),...` members that may be submitted |

Run `npm ci --ignore-scripts` again: this adds `@zowe/zos-jobs-for-zowe-sdk`. Restart the adapter and backend.
Use a user ID that can write only the USS folder and submit only what you intend: an allowlisted JCL member
does whatever it says, and anyone who can edit the member changes what it does.

The job's `SH <folder>/run.sh` line must fit 72 characters, so keep the USS root under about 30.

## Demonstration flow

1. `POST /api/projects`, then `import-zosmf` with `resolve_copybooks: true`.
2. `POST /api/runs` from the snapshot module; wait for `completed`. This needs Docker and Gemini.
3. `POST /api/runs/{id}/reviews` with `approve`.
4. `POST /api/runs/{id}/deployments`; show the record; `POST /api/deployments/{id}/approve`.
5. `POST /api/deployments/{id}/executions` with a test case id.
6. `POST /api/mainframe/jobs/{id}/refresh` until `finished`; show `retcode`, `parity` and `spool`.

## For Member 3 (VS Code extension)

- Offer deploy and run actions only when `capabilities` says `deploy` or `run_python`.
- Planning and approving are two user actions. Show `directory`, the candidate digest and `requested_by`
  before sending `confirm: true`. Never send it automatically.
- Show `integrity_failed` as a failure, and `current: false` as out of date.
- There is no push: call `refresh` every few seconds until `finished` or `failed`.
- On `not_deployable`, list `detail.reasons`.
- Never ask for mainframe credentials; the adapter holds them.

## For Member 1 (validation)

To check on an authorized z/OS system, in this order, recording versions and every non-200 body:

1. `capabilities`, then `GET /api/mainframe/uss` lists the root.
2. Deploy; `integrity.result` is `match`. Confirm in USS that the folder is new.
3. Run a case. **Encoding is the main unknown:** the adapter uploads UTF-8 bytes, `chtag`s them and sets
   `_BPXK_AUTOCVT=ON PYTHONUTF8=1`. Confirm Python reads the source and input and that `stdout.txt` is UTF-8.
4. Confirm a failing program gives a return code other than `CC 0000`.
5. Submit an allowlisted JCL member and compare the spool with SDSF.

## Limits

- One candidate file per deployment; test files must have names valid on USS and at most 1 MB.
- Parity compares exit status, stdout, stderr and the case's output files with the COBOL results produced in
  the **sandbox** (GnuCOBOL), not with a run of the COBOL on z/OS.
- Deployed folders are never deleted. An interrupted upload or submission is recorded as `failed` and not
  retried: check USS and SDSF, because it may have reached the mainframe.
- Job records are not part of the run export.
