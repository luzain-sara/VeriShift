# Mainframe round trip: audit, plan and API contract

Audience: the Studio, VS Code extension and engine owners.

Branch `feature/engine`, created from `rach/m2-backend` at `ade5b6a`; `rach/m2-backend` is unchanged, so merging `feature/engine` into it is a fast-forward. Not merged anywhere. Take it with `git fetch origin && git switch feature/engine`.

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
| `GET /api/mainframe/capabilities` | | `{provider, environment, deploy, run_python, uss_root, jcl_members, problem}` |
| `GET /api/mainframe/uss?path=` | | `{path, entries: [{name, type, size}], truncated}` |
| `GET /api/mainframe/datasets/{dataset}/members/{member}` | | `{dataset, member, content}`; read only, at most 500,000 bytes |
| `GET /api/mainframe/uss/file?path=` | | `{path, content}`; UTF-8 text under the USS root, at most 1,000,000 bytes |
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
evidence_sha256, host, environment, directory, files[{name, sha256, size}], integrity, requested_by, approved_by, error_code, created_at,
decided_at, current`. `status`: `planned`, `deploying`, `deployed`, `integrity_failed`, `failed`.
`current: false` means the run's candidate or suite has changed since.

**Job:** `id, kind (python|jcl_member), deployment_id, test_case_id, member, environment, jobname, jobid, status, retcode,
spool[{stepname, ddname, content, truncated}], parity, requested_by, error_code, created_at, finished_at`.
`status`: `submitting`, `submitted`, `active`, `finished`, `failed`.
`parity` (Python jobs): `{verdict: match|mismatch|error, channels: [...], diffs: [...]}` against the COBOL
output recorded in the deployment's evidence.

## Setup

Nothing below has run against a real mainframe. Start from [ZOWE.md](ZOWE.md), then add to the **adapter**
environment:

| Variable | Meaning |
|---|---|
| `ZOWE_ADAPTER_ENVIRONMENT` | label shown on capabilities, deployments and jobs, e.g. `IBM Z Trial`; default `unlabelled`; the stand-in sends `stand-in` |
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

## Authentication and what approval means

Without `VERISHIFT_API_TOKEN` only loopback callers are answered. With it, send `Authorization: Bearer <token>`.
It is **one shared token**: the backend does not authenticate people. `reviewer`, `requested_by` and `approver`
are names the client typed and are recorded as given. Do not present them as verified identities.

**An approve needs verified evidence.** The server refuses it for mismatched, mock, unsealed or changed evidence,
and it must name `trust.evidence_revision` of the evidence that was reviewed (see `trust.approval_blockers`).
A missing revision is 422. Reject and needs_changes are always accepted. Every new publication of evidence,
including `POST /api/runs/{id}/reverify`, needs a new approve. Without a Gemini key an edit is not re-verified
automatically: call `reverify`.

### Contract changes (Studio and Connect)

- `GET /api/runs/{id}/evidence` and the export's `evidence_view` now carry
  `acceptance: {verification_state, human_decision, verified_acceptance}`.
- `verification_state`: `verified`, `failed` (mismatch), `inconclusive`, `unavailable` (nothing ran), `mock`,
  `unattested` (evidence not written by this server's pipeline) or `unverified` (no current evidence).
- Review rows carry `evidence_revision` and the `verification_state` at the time of the decision.
- An approve stops being current when the candidate, suite **or evidence** changes.
- Deployment additionally requires sealed evidence and a current approve bound to that evidence revision.
- Runs and approvals stored before this change must be reverified and approved again before deployment.
- Show "Verified and approved" only when `verified_acceptance` is true. Otherwise show the state.

## Errors

| Status and `detail.code` | Meaning |
|---|---|
| 401 `unauthorized` | missing or wrong token |
| 403 `path_not_allowed`, `jcl_not_allowed` | outside the USS root or JCL allowlist |
| 404 `run_not_found`, `deployment_not_found`, `job_not_found`, `test_case_not_found`, `mainframe_not_found` | |
| 409 `stale_candidate`, `not_deployable` (with `reasons`), `deployment_not_planned`, `deployment_not_deployed`, `integrity_failed`, `uss_folder_not_created` | state does not allow it |
| 422 | invalid body (`confirm` must be `true`), `unsupported_test_case`, `uss_path_too_long` |
| 502 `mainframe_*`, `integrity_failed`; 504 `mainframe_timeout` | the mainframe or adapter failed |
| 503 `mainframe_not_configured` | provider, profile, USS root or Python path missing |

`docs/openapi.json` lists the codes of every route.

## Examples (fixtures)

Real responses of this backend against the stand-in, with the sandbox faked. Each file holds the request and
the response: `docs/v2/fixtures/` `mainframe_capabilities_standin`, `deploy_refused_mock_evidence`,
`deployment_planned_standin`, `deployment_deployed_standin`, `uss_listing_standin`, `job_submitted_standin`,
`job_finished_standin` (`.json`).

## For the Studio owner

- Read `capabilities` first. If `environment` is `stand-in`, show a permanent "stand-in, not a mainframe"
  banner; always show `environment` next to a deployment or job.
- In a run's review view add, only when `deploy` is true: "Plan deployment" (`POST .../deployments`), then a
  separate confirmation that shows candidate digest, host, environment and directory before
  `POST .../approve`. Never chain the two.
- Show `parity.verdict` separately from job `status`: `finished` does not mean the program succeeded.

## Encoding

| Path | Handling | Tested |
|---|---|---|
| Dataset members | z/OSMF text transfer; `ZOWE_ADAPTER_ENCODING` sets the code page; backend reads UTF-8, else ISO8859-1; trailing blanks and columns 73-80 kept | stand-in |
| Deployed `candidate.py`, inputs | binary upload of UTF-8, read back binary; SHA-256 equals the approved candidate | stand-in |
| `run.sh` | text upload, so z/OSMF converts it to the system code page for the shell | stand-in only checks content |
| Python on z/OS | `chtag -tc UTF-8`, `_BPXK_AUTOCVT=ON`, `_CEE_RUNOPTS=FILETAG(AUTOCVT,AUTOTAG) POSIX(ON)`, `PYTHONUTF8=1` | **not tested on z/OS** |
| stdout, stderr, output files | downloaded binary and decoded as UTF-8; other encodings are a diff, never a match | fixture bytes |
| JCL spool | z/OSMF text | **not tested on z/OS** |

The digest describes the bytes stored in USS. Imported COBOL is converted, so its digest describes the
converted text, not the EBCDIC record bytes. The variables follow IBM's
[_BPXK variables](https://www.ibm.com/support/knowledgecenter/en/SSLTBW_2.3.0/com.ibm.zos.v2r3.bpxb200/bpxkenv.htm)
and community guidance for IBM's Python SDK; check them against the Python version on the target.

**First live test (harmless):** before any banking deployment, in USS run
`printf 'print("caf\\u00e9 \\u20b9 ok")' > /tmp/v.py; chtag -tc UTF-8 /tmp/v.py` with the same three exports,
run it, and check the output bytes with `od -x`.

## Getting a real z/OS (needs a person)

| Option | Cost | What is known |
|---|---|---|
| [Zowe IBM Z Trial](https://early-access.ibm.com/software/support/trial/cst/welcomepage.wss?siteId=936&tabId=2216&w=1) | free, IBM ID | 3 days, ready in about 2 hours. **Try first**. Page dated 2023; Python and JCL rights unconfirmed |
| [IBM Z trials](https://www.ibm.com/products/z/trials) | free | catalogue of virtual z/OS trials |
| [IBM Z Xplore](https://ibm.com/products/z/resources/zxplore) | free | teaches JCL, Python, USS; direct z/OSMF/Zowe use by our tools unconfirmed |
| Wazi as a Service (IBM Cloud) | paid | not to be used without approval |

Human steps: create an IBM ID, accept the terms, request the trial (time it so the 3 days cover the demo),
read the emailed host, port and user, set up a Zowe profile and the certificate, create the USS folder, find
`python3` (`which python3`). Then check in order: `POST /api/mainframe/test`, datasets, member import,
`GET /api/mainframe/uss`, the harmless Python test, a JCL member, deployment, execution. Check the terms
allow running your own code. Never commit the credentials.

## Validation status

CI (`.github/workflows/engine-validation.yml`, Ubuntu, real Docker, GnuCOBOL), commit `6decfb1`: 1299 tests
ran, 0 failed, 3 skipped (1 needs an old development database; 2 are Windows-only and pass on Windows).

| Hand-written reference candidates (real sandbox) | ACCTPOST | INTPOST |
|---|---|---|
| Rules extracted | 19 | 8 |
| COBOL and Python cases matching (final suite) | 18 of 18 | 12 of 12 |
| Mutants killed, before → now | 14/15 → 15/15 | 5/10 → 7/10 |
| Seeded defect | detected, deployment refused | detected, deployment refused |
| Deployment | stand-in only | stand-in only |

The added cases were generated without a model (targeted generation now also covers record loops) and
accepted only after COBOL and Python agreed on them. INTPOST's 3 survivors are equivalent by inspection
(`balance >= 0`, `days >= 0`, `days > -1`: each can only compute an interest of 0.00, as the original does).
They stay in the score.

**Gemini translation of this repository: not run** (no API key was available). Nothing here shows that the
Engine can convert it. To run it:

1. Luzain verifies that GitHub's `gemini` environment can require reviewers and restrict deployments to
   `integration-engine-plus-v2`. Use an environment-scoped `GEMINI_API_KEY` only after verifying both protections.
   Set `GEMINI_MODEL` to the model validated in Phase 8A and 8C. If the protections are unavailable, use the local
   Docker procedure below.
2. Check the `gemini-validation` artifact for `banking-gemini-report.json` and `banking-generated/`.
   A green job without these files does not establish Gemini execution.

On a trusted Docker host, follow [the final Engine handover](FINAL_ENGINE_HANDOVER.md#trusted-host-validation).

## Live z/OS check with Zowe CLI (not yet run anywhere)

A person registers, receives the host and credentials, and runs `zowe config init` (it keeps the password in
the OS credential store). Replace `HLQ` and `/u/you`.

```sh
zowe zosmf check status
zowe zos-files list data-set "HLQ.*"
zowe zos-files list all-members "HLQ.COBOL"
zowe zos-files download data-set "HLQ.COBOL(PROG)" -f PROG.cbl
zowe zos-files download data-set "HLQ.COPYLIB(RECORD)" -f RECORD.cpy
zowe zos-files list uss-files /u/you
zowe zos-files create uss-directory /u/you/vs-smoke          # proves write permission
printf 'import sys\nprint(sys.version)\nprint("smoke ok")\n' > smoke.py
zowe zos-files upload file-to-uss smoke.py /u/you/vs-smoke/smoke.py --binary
zowe zos-files download uss-file /u/you/vs-smoke/smoke.py --binary -f smoke.back.py && cmp smoke.py smoke.back.py
zowe zos-jobs submit local-file smoke.jcl --wait-for-output
zowe zos-jobs view all-spool-content --jobid JOBnnnnn
```

`smoke.jcl` (add the job card your system requires; take the Python path from the system's documentation):

```
//VSSMOKE  JOB (ACCT),'SMOKE',CLASS=A,MSGCLASS=H
//RUN      EXEC PGM=BPXBATCH,PARM='SH chtag -tc ISO8859-1 /u/you/vs-smoke/smoke.py;
//             _BPXK_AUTOCVT=ON /path/to/python3 /u/you/vs-smoke/smoke.py'
//STDOUT   DD SYSOUT=*
//STDERR   DD SYSOUT=*
```

Success is `CC 0000` and `smoke ok` in STDOUT. Registration, credentials, the USS folder and permission to
submit jobs all need a person.

| Capability | Live z/OS | Real Docker (local COBOL and Python) | Stand-in or fixture |
|---|---|---|---|
| Ingestion, dependencies, rules | no | yes | |
| COBOL execution, Python execution, comparison, mutation | no | yes | |
| Gemini translation | no | no (not run here) | fake client |
| Dataset and copybook retrieval | no | | yes |
| USS deployment, integrity | no | | yes |
| JCL submission, job results, remote Python | no | | yes (nothing executes) |

## Demonstration

**Path A (real mainframe):** only after the checks above pass on the target. Then the "Demonstration flow".

**Path B (local):** `python tools/banking_validation.py --stand-in --report banking-report.json`
(see `samples/banking/README.md`). Say aloud: COBOL and Python really execute in Docker; the candidates are
hand-written unless the Gemini run was done; the mainframe side is a stand-in that stores files and executes nothing.
