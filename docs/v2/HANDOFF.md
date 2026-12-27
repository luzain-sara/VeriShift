# v2 integration handoff

Branch `rach/m2-backend`. API reference: [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md) and [API_V2.md](API_V2.md).

## What has and has not been run

The author's machine has no Docker, no GnuCOBOL, no Gemini access and no mainframe. Real execution ran in GitHub
Actions (Ubuntu) on 26 December, on commit `2a0776d`
([run](https://github.com/luzain-sara/VeriShift/actions/runs/51905192153); the sandbox jobs in that run are for a
separate, unmerged experiment). The temporary harness branch that produced it has been removed, so to repeat it
follow the runbook below.

| Check on `2a0776d` | Result |
|---|---|
| Docker tests | 13 passed, 0 skipped |
| Backend suite | 1181 passed, 0 failed, 3 skipped (2 Windows-only, 1 needs an old dev database) |
| Synthetic external dataset, documented commands | scored; 8 of 8 executions; D01 detected |
| COBOL compilation and derived contracts; v2 evaluation; frozen v1 benchmark; extended mutation | jobs passed |

Not run anywhere: any live Gemini call (translation, repair, test generation), Studio against a real execution,
Docker Desktop on Windows, an independent evaluation, z/OSMF against a real system.

Where "Expected" below describes a Gemini step, it is what the code should print, not an observed run.

## Open defect for the sandbox owner (Member 1)

A host-side timeout is recorded as `timeout` without confirming that the program had started. A hung Docker daemon
therefore counts as execution, and can enter mutation results. Reproduce: make `docker run` sleep past the case
limit and call `sandbox.run_case`. The fix belongs in `backend/app/executor/sandbox.py`; it is not in this branch.

## Member 2, 26 December: coordination with `luzain/phase2-sandbox-reliability`

- No file is changed on both branches (`git merge-tree` against `557ff2c`/`2e61f66` reports no conflict). The two
  have not been tested together.
- `ExecResult.undecoded_sha256` is compatible: optional, defaults to null. The evaluation harnesses already read it
  when present; without it, text containing U+FFFD is `unavailable_evidence`, never a match.
- The digest covers only the retained bytes of a truncated output (truncated results are never scored).
- With the digest null on both sides, `verification.compare` still calls equal U+FFFD text a match; only approval
  is blocked. Owner: Member 1.
- A stderr digest covers the program's bytes, not messages the sandbox appends to the text afterwards.

## Member 1 (Luzain): summary

- **Code:** `rach/m2-backend`, last code change `24a266c`. Setup is step 0 below.
- **To validate:** real Docker on `24a266c` or later (CI ran `2a0776d`; only coverage counting and documents changed
  since), Docker Desktop on Windows, and every live Gemini step (5 and 6). `sandbox-real-docker.yml` does not run on
  pushes to this branch: run steps 2 and 3.
- **Your defect:** the sandbox `timeout` issue above.
- **Independent evaluation:** [EXTERNAL_DATASETS.md](../../evaluation/v2/EXTERNAL_DATASETS.md); the cases must come
  from someone other than the backend author.
- **Studio:** see "Studio" below (execution badge and candidate SHA).
- **Limits:** subset COBOL parser; loan contracts only for `loan-processing-v1`; other programs get contracts and gap tests only in the
  single-record forms in API_V2.md, none of it yet run on real GnuCOBOL or live Gemini; no Zowe adapter; a `CALL` to another file
  is unsupported; public GitHub only; z/OSMF untested on a real system; one shared token, no user accounts or roles,
  rate limiting is opt-in and per process; one backend process.

## Member 1 (Luzain): runbook

Commands are PowerShell from the repository root unless a step says otherwise. On Linux use `.venv/bin/python`,
`export NAME=value` and `curl`.

### 0. Setup

```powershell
git fetch origin
git switch rach/m2-backend
git pull --ff-only
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r backend/requirements.txt -r backend/requirements-core.txt
docker build -t verishift-cobol:latest sandbox/cobol
docker build -t verishift-python:latest sandbox/python
```

Linux, before anything else: `sudo apt-get install -y acl`, then `python3.11 -m venv .venv` and
`sh sandbox/build.sh`. Without `setfacl` every run is `infra_error` and nothing executes.

Expected: `docker image ls` lists both images. If you use other tags, set `VERISHIFT_COBOL_IMAGE` and
`VERISHIFT_PYTHON_IMAGE`; if `docker` is not on `PATH`, set `VERISHIFT_DOCKER_BIN` to its full path.

Environment of the process that starts the backend (**no `.env` file is read**):

| Variable | Needed for | Value |
|---|---|---|
| `GEMINI_MODEL`, `GEMINI_API_KEY` | every verification run, translation, repair | an available model; your key |
| `VERISHIFT_MAX_API_CALLS` / `VERISHIFT_MAX_TOKENS` / `VERISHIFT_REQUEST_SECONDS` | recommended for the live steps | `10` / `80000` / `60` (never tried against live Gemini) |
| `VERISHIFT_EXTENDED_MUTATIONS` | step 7 only | `1` |
| `VERISHIFT_DB_PATH` | optional, to keep test runs apart | a file path |
| `VERISHIFT_API_TOKEN` | **leave unset for these steps and for Studio** | Studio sends no token. The two HTTP scripts send it if set |

Live steps cost Gemini requests on your key.

### 1. Start the backend

```powershell
$env:GEMINI_MODEL = "<an available Gemini model>"
$env:GEMINI_API_KEY = "<your key>"
$env:VERISHIFT_MAX_API_CALLS = "10"; $env:VERISHIFT_MAX_TOKENS = "80000"; $env:VERISHIFT_REQUEST_SECONDS = "60"
cd backend
..\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

In a second terminal: `curl.exe http://localhost:8000/api/health`

Expected: `{"status":"ok","docker":{"available":true,"detail":"<Docker server version>"}}`, and no "pipeline
disabled" line in the backend output. Run one backend process per database.

| Symptom | Cause |
|---|---|
| Log: `verification pipeline disabled (configuration error)` | `GEMINI_MODEL` or `GEMINI_API_KEY` is missing in that terminal |
| Log: `... (dependency error)` | `backend/requirements-core.txt` is not installed |
| Startup stops, naming a `VERISHIFT_*` variable | its value is invalid; fix or unset it |
| `docker.available` is `false` | `detail` says why: not on `PATH`, or Docker Desktop is not running |
| `403 forbidden_client` / `forbidden_host` | you are not calling from this machine by a loopback name; see "Access and limits" in [API_V2.md](API_V2.md) |

### 2. All backend tests

```powershell
.venv\Scripts\python -m pytest -q -rs backend/tests evaluation/test_independent_docker_evaluation.py
```

Expected with Docker: no failure and no "Docker unavailable" skip. `no pre-existing dev database on this
machine` may still be skipped. The tests use their own temporary databases and test doubles for Gemini.

### 3. The 13 real Docker tests

```powershell
.venv\Scripts\python -m pytest -q -rs backend/tests/test_docker_integration.py
```

Expected: `13 passed`. **A skip is not a pass.** `.github/workflows/sandbox-real-docker.yml` runs the same file
on Linux and requires exactly 13 with none skipped. On a failure, send the test name and output.

### 4. Compile the v2 COBOL fixtures

```powershell
.venv\Scripts\python tools/v2_compile_check.py
```

It expands copybooks with the backend's resolver and compiles six programs in the sandbox: the split loan
project, the two rule-extraction fixtures and the three evaluation programs.

Expected: one `...: ok` line each, then `RESULT: PASS` (exit 0). Exit 1 prints the `cobc` messages for each
failure: send them. Exit 2 (`NOT RUN`) means Docker was not found.

### 5. Project workflow with live Gemini modernization

With the backend from step 1:

```powershell
.venv\Scripts\python tools/v2_project_run.py --export .integration/handoff/loan.json
```

It imports `samples/v2/loan_project` (the loan program split into three copybooks), creates a run with no
Python candidate, so **Gemini translates it live**, then verifies it against the COBOL with the 10-case suite
`frontend/src/samples/loan_processing_initial_suite.json`.

Expected: `status: completed`, `execution: {"status": "real_sandbox", "coverage": "complete", ... "mismatched": 0, "errored": 0}`,
`mutation:` totals, `derived contracts:` with six rules (balance, rate and days range rejection; interest;
penalty; total), then `RESULT: PASS`.

| Output | Meaning and next step |
|---|---|
| `NOT RUN: no verification pipeline...` | see step 1 |
| `Pipeline stopped (IntelligenceError: quota)` | Gemini rate limit; wait and rerun |
| `... (IntelligenceError: api_failure)` | wrong model name, key without access, or no network |
| `... (IntelligenceError: invalid_response)` | the model did not return the required JSON; record the model and send the export |
| `... (IntelligenceError: candidate_syntax` / `candidate_protocol` / `candidate_dependency` / `module_mapping` / `module_dependencies` / `module_names)` | the translation was rejected before execution; a real modernization defect to record |
| `... (IntelligenceError: input_budget)` or `BudgetExceeded` | budget too small; check the three budget variables |
| mismatches | the translation differs from COBOL. That is a finding, not a tool failure: keep the export |
| every result `infra_error` | sandbox setup; on Linux install `acl` |
| `reference_contradicts_contract` | the rule extractor read the COBOL wrongly: send the export |
| `not_exercised` | the suite does not reach that rule; take inputs from `GET /api/runs/{id}/test-proposals` |

The backend does not record which model translated a run. Write down `GEMINI_MODEL` with the export.

### 6. Live repair, before and after

```powershell
.venv\Scripts\python tools/v2_live_repair.py
```

It creates a run from `samples/loan_processing.cob` whose Python candidate is `samples/reference.py` with one
seeded defect (penalty after 90 days instead of 30), verifies it, asks Gemini for a repair, prints the diff,
and **asks you before applying it** (`--yes` skips the question).

Expected: `before:` `real_sandbox` with `"mismatched": 4` (cases T-003, T-005, T-007, T-009); a diff restoring
30; `after:` `"matched": 10, "mismatched": 0`; `RESULT: PASS`. Record both lines and the model.

| Output | Meaning |
|---|---|
| `before:` has no mismatch, or `mock` | the seeded defect was not measured by real execution: stop and report |
| `502 gemini_failed` / `repair_failed` | no proposal; the body names the error code |
| `502 invalid_proposal` | refused: `no_change`, `unrelated_changes`, `module_layout_changed` or `unusable_text` |
| `422 budget_exceeded` | raise the budget variables |
| `after:` still mismatched | the repair was wrong. Record it as such |

### 7. Extended mutation operators

Stop the backend, set `$env:VERISHIFT_EXTENDED_MUTATIONS = "1"`, start it again, repeat step 5 with
`--export .integration/handoff/loan-extended.json`.

Expected: a limitation line `Mutation accounting: generated=N scored=M
not_scored=K`, with more mutation operators than in step 5. Gemini may translate differently on each run, so
compare totals only if both runs kept the same candidate. Unscored mutants are not counted as killed. Mutation runs only when the baseline matches. Check
that the new operators' killed, survived and invalid results make sense, and that rescoring finished within
`VERISHIFT_MAX_EXECUTIONS` (500). Unset the variable afterwards.

### 8. v2 evaluation

Read [the evaluation README](../../evaluation/v2/README.md) first. Keep extended mutations either on or off
for all three programs and say which.

```powershell
# a. Offline consistency of the dataset (no Docker, not a result).
.venv\Scripts\python evaluation/v2/run_evaluation.py --consistency
# b. Real run of the frozen suites.
.venv\Scripts\python evaluation/v2/run_evaluation.py
# c. Run VeriShift on each program with its initial suite only (backend from step 1).
foreach ($p in "tiered_late_fee", "daily_accrual", "settlement") {
  .venv\Scripts\python tools/v2_project_run.py --source evaluation/v2/programs/$p --module program.cbl --suite evaluation/v2/programs/$p/initial_suite.json --export .integration/handoff/$p.json
}
# d. Score the suites those runs ended with.
.venv\Scripts\python evaluation/v2/run_evaluation.py --model $env:GEMINI_MODEL --suite tiered_late_fee=.integration/handoff/tiered_late_fee.json --suite daily_accrual=.integration/handoff/daily_accrual.json --suite settlement=.integration/handoff/settlement.json
```

Step c uploads only `.cbl` and `.cpy` files, so defects and held-out cases never reach the backend or Gemini.
Run step d in the same terminal setup, or type the model name.

Expected: exit 0 when all three programs are scored; 1 if any is `NOT SCORED` or failed; 2 (`NOT RUN`) without
Docker. Each run writes `evaluation/v2/results/<time>.json`. `NOT SCORED` lists cases where COBOL, the
reference or a hand-derived line disagree: send them to me. **Do not edit a defect or case to improve a
score.** Report all three programs, including errors and undetected defects.

Because the dataset's author also wrote the operators, add independently authored defects as described in
[independent/README.md](../../evaluation/v2/independent/README.md), and commit them before the run.

For your own programs, cases and expected outputs, use a separate dataset folder
([EXTERNAL_DATASETS.md](../../evaluation/v2/EXTERNAL_DATASETS.md)):

```powershell
.venv\Scripts\python evaluation/v2/run_evaluation.py --dataset path\to\folder --validate
.venv\Scripts\python evaluation/v2/run_evaluation.py --dataset path\to\folder
```

### 9. Vite proxy compatibility

```powershell
cd frontend
npm ci
npm run dev          # http://localhost:5173, forwards /api to port 8000
```

With the backend running, in another terminal:

```powershell
curl.exe http://localhost:5173/api/health
Invoke-RestMethod -Method Post -Uri http://localhost:5173/api/projects -Headers @{ Origin = "http://localhost:5173" } -ContentType "application/json" -Body '{"name":"proxy check"}'
```

Expected: the health JSON, then the created project. Then use Studio as before: create a run, edit the
candidate, review. Use `localhost`, not `127.0.0.1`, for port 5173: the dev server may listen on IPv6 only.

| Symptom | Cause |
|---|---|
| `502` and `http proxy error ... ECONNREFUSED` in the Vite terminal | the backend is not on port 8000 |
| `401 unauthorized` | `VERISHIFT_API_TOKEN` is set; unset it for Studio |
| `403 forbidden_origin` | the page is served from an origin that is neither local nor in `VERISHIFT_CORS_ORIGINS` |

### Further real checks

1. **Invalidation:** approve a run, then edit its candidate or test cases; `latest_human_decision` must no
   longer be `approve`.
2. **Restore:** checkpoint a project, edit a candidate, restore. The run must be reverified from a new
   candidate version with no earlier approval shown as current. See "Restore and checkpoints" in
   [API_V2.md](API_V2.md) for what restoring does not bring back.
3. **Git import over the network:** `POST /api/projects/{project_id}/import-git` with a public repository;
   `commit_sha` must match GitHub.
4. **Files to review:** existing backend files changed since `main` are `config.py`, `db.py`, `main.py`,
   `routers/runs.py`, `pipeline/orchestration.py` (extended flag, accounting note), `pipeline/mutation.py`
   (extended operators) and `pipeline/review.py` (coverage reports only what ran). `cobol_syntax.py`,
   `extraction.py`, `proposals.py` and `rule_contracts.py` in `pipeline/` are new. `pipeline_runtime/`,
   `executor/`, `sandbox/` and `frontend/` were not edited.

## Mainframe validation: pending

The connector is a direct, read-only z/OSMF REST integration. It does not use the Zowe CLI or SDKs. **It has
only been tested against fake servers.** Do not describe it as validated until the list below has been done on
a system the team is authorized to use. Without one, say in the demo that it is untested.

Set the `VERISHIFT_ZOSMF_*` variables ([API_V2.md](API_V2.md)) with a read-only account and a narrow
allowlist. Never put the credentials in the repository. A wrong password can lock the user ID after repeated
tries, so check it once with `POST /api/mainframe/test` before anything else.

| Check | Expected |
|---|---|
| `POST /api/mainframe/test` | success with the CA configured; a wrong CA gives `502 mainframe_tls_failed` |
| list data sets and members | names match ISPF; `truncated` is `true` when more than 500 exist |
| a dataset outside the allowlist | `403 dataset_not_allowed` |
| import one program and its copybooks | content matches the member: brackets, `\|`, `#`, `@`, currency signs (code page conversion) |
| sequence numbers or text in columns 73-80 | the parser still reads the program; report what it does |
| the imported module | resolves (`dependencies`) and compiles |

Record the z/OS and z/OSMF versions and any non-200 status with its body.

## Reporting a defect

Send one block per defect, with the run id and export where there is one. Do not include keys or passwords.

```
Title:
Reproduction steps:        commit, command or request, environment variables set (names only), output
Root cause:
Minimal corrective change:
Regression test:           file and test name
Local test results:        command and the actual counts
Still needs real validation:
```

The reporter fills in the first two; whoever fixes it fills in the rest.

## Member 3: VS Code extension

Read [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md) and [fixtures/](fixtures/). Flow: create a project, import
workspace files with relative paths, check `dependencies`, create a run, poll `GET /api/runs/{id}/progress`,
show `rules` with their `source_refs`, then repair and review. Always send `expected_candidate_sha256`. Show what
ran from the `execution` object of `GET .../evidence`, never from `execution_mode`
([INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md) section 4.3). Background repair (`"background": true`) plus `.../cancel` suits a progress
notification. Read an optional token from VS Code secret storage and send it as a bearer header. Call the
backend from the extension host; a webview would need a CORS entry.

- **Extracted rules:** `GET /api/projects/{project_id}/rules?module_path=...` needs no run and suits hover or
  gutter annotations. Show `proven: false`, the contract `provenance` and any `limitations`; do not present a
  derived rule as verified. These are separate from the Gemini-listed `rules` of a run.
- **Git import:** public `github.com` URLs only; show `commit_sha` and the `skipped` list. There is no private
  repository support, so never ask the user for a token.
- **Dependency graph:** show `order_complete: false` prominently, since edges may be missing.
- **Restore:** a restored candidate is unverified until the new run finishes. `GET .../versions` also has
  origins `restore` and `checkpoint`.
- **Mainframe:** offer the import only when `GET /api/mainframe/status` says `configured`. Never ask the user
  for mainframe credentials; they are server configuration.

**Endpoints:** `POST /api/projects`, `.../import`, `.../import-git`, `.../import-zosmf`, `GET .../dependencies`,
`.../graph`, `.../rules`; `POST /api/runs`, `GET /api/runs/{id}/progress`, `/evidence`, `/rules`, `/test-proposals`,
`/versions`; `.../repair-proposals` with `/apply`, `/reject`, `/cancel`.

**Candidate SHA:** `candidate_sha256` from `.../evidence`; which calls require it is in INTEGRATION_GUIDE section 4.5.

**Repair status:** `generating`, `proposed`, `applied`, `rejected`, `stale`, `failed`, `cancelled`. After applying,
`verification_after.status` is `pending`, `executed`, `incomplete`, `not_executed` or `superseded`.

**Authentication and errors:** without `VERISHIFT_API_TOKEN` only loopback requests are answered; with it send
`Authorization: Bearer <token>`. v2 errors are `{"detail": {"code", "message"}}`; schema errors are a list; v1 run
routes and stale reviews or edits use a string. Codes: "Errors on v2 routes" in [API_V2.md](API_V2.md).

## Studio

No frontend file was changed. New data to surface: `provenance` in the export, rule status, extracted rules,
repair proposals. `frontend/src/api/types.ts` does not yet list the new optional fields.

Needed: take the execution badge from `execution` on `GET .../evidence` (`execution_mode` only names the
configured sandbox), show incomplete coverage as incomplete, and send `expected_candidate_sha256` with reviews
and edits.

Behaviour changes to know about: a request body that is not UTF-8, or holds NaN, infinity or unpaired
surrogates, is now refused with `422 invalid_body`; without a token only local requests are answered; with a
token every path except health and the API documentation needs it.

## Evaluation folders

The frozen V1 benchmark in `evaluation/` is unchanged; v2 data is only in `evaluation/v2/`. The extended
operator names were taken from the v2 requirements. The V1 held-out file names (which mention rounding and
skipped records) were visible in the file listing; their contents were not opened. A comparison of V1 and V2
should use defects chosen by someone who did not write the operators, run both under the same budgets, and
report exclusions and failures.
