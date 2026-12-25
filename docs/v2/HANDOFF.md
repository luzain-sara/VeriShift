# v2 integration handoff

Nothing in v2 has been run against Docker, GnuCOBOL or live Gemini. All v2 execution results so far come from
test doubles labelled `mock`.

## Member 1 (Luzain): real execution

Prerequisites: Docker Desktop, both sandbox images, `GEMINI_MODEL` and `GEMINI_API_KEY` in the backend
environment, `backend/requirements.txt` and `backend/requirements-core.txt`.

1. Full suite, including the 13 real Docker tests (they must pass, not skip):
   `python -m pytest backend/tests evaluation/test_independent_docker_evaluation.py`
2. Start the backend (`cd backend; uvicorn app.main:app`), then from the repository root:
   `python tools/v2_project_run.py`
   It imports `samples/v2/loan_project` (the existing loan program split into three copybooks), runs the
   suite `frontend/src/samples/loan_processing_initial_suite.json` and exits 0 only for a completed run with
   `real_sandbox` evidence and no mismatch or error. The expanded source equals `samples/loan_processing.cob`
   line for line (checked by `test_sample_expands_to_the_original_program_with_file_provenance`).
3. Repeat step 2 with `VERISHIFT_EXTENDED_MUTATIONS=1` set for the backend. Check the new operators produce
   sensible killed/survived/invalid results and that the execution budget still completes the rescoring.
4. Repair, real before and after: edit the run's candidate to change the penalty threshold
   (`POST /api/runs/{id}/candidate`), wait, `POST .../repair-proposals`, then apply. Expected behaviour: the
   edit shows a mismatch above 30 days; the applied version is reverified by the pipeline. Record the actual
   counts from `GET .../repair-proposals`.
5. Invalidation: after approving a run, edit the candidate or test cases and confirm
   `latest_human_decision` is no longer `approve`.
6. Check the changed pipeline files: `pipeline/orchestration.py` (flag and accounting note) and
   `pipeline/mutation.py` (extended operators). `pipeline_runtime/` was not edited; the new routes import
   its `limits.py` settings.

7. Rule extraction against real COBOL: step 2 now also prints `derived contracts:`. With real execution, six
   are expected (range rejection of balance, rate and days; interest; penalty; total). None may say
   `reference_contradicts_contract`: that would mean the extractor read the COBOL wrongly. `not_exercised`
   means the initial suite does not reach it; take the boundary inputs from
   `GET /api/runs/{id}/test-proposals`, `PATCH` them into the suite and check again.
8. Git import over the network from the demo machine:
   `POST /api/projects/{project_id}/import-git` with a public repository. Confirm `commit_sha` matches GitHub.
9. Compile the two extraction fixtures (`cobc -x -free samples/v2/rules/shipping_tiers.cbl`, inside the
   sandbox image). They were written without a compiler. `unsupported_flow.cbl` must also compile.

Please report failures with the run id and the export file.

### Held-out evaluation (`evaluation/v2/`, read its README first)

1. `python evaluation/v2/run_evaluation.py`. If any program is reported `NOT SCORED`, send me the listed
   lines: either the COBOL does not compile or a hand-derived expectation is wrong. Do not edit a defect or
   case to improve a score.
2. For each program, run VeriShift with its `initial_suite.json` only, then score the resulting suite with
   `--suite <program>=export.json`. Report all three programs, including errors and undetected defects.
3. Because the dataset's author also wrote the operators, please add at least a few defects of your own.

### Access guard (check early: it can change how you reach the backend)

Without `VERISHIFT_API_TOKEN` only loopback requests with a loopback `Host` are answered. If you open Studio
or the API from another machine or through a tunnel, you will get `403`; see "Access and limits" in
[API_V2.md](API_V2.md). Please confirm Studio works through the Vite proxy as before.

### Restore and checkpoints

With a real pipeline: checkpoint a project, edit a candidate, restore the checkpoint, and confirm the run is
reverified from a new candidate version and no earlier approval is shown as current.

### Mainframe connector (only if a z/OS system is available)

Set the `VERISHIFT_ZOSMF_*` variables (see [API_V2.md](API_V2.md)) with a read-only account, then
`POST /api/mainframe/test`, list datasets and members, and import one program with its copybooks. This has
never run against real z/OSMF: check the dataset and member listing shapes, character conversion, and whether
sequence numbers in columns 73-80 affect parsing. Without a mainframe, say in the demo that it is untested.
Never put the credentials in the repository.

## Member 3: VS Code extension

Read [API_V2.md](API_V2.md) and [fixtures/](fixtures/). Flow: create project, import workspace files with
relative paths, check `dependencies`, create a run, poll `GET /api/runs/{id}/progress`, show `rules` with
their `source_refs`, then repair and review. Always send `expected_candidate_sha256`, and always show
`execution_mode`. Background repair (`"background": true`) plus `.../cancel` suits a progress notification.
Read an optional token from VS Code secret storage and send it as a bearer header. Call the backend from the extension host; a webview would need a CORS entry.

Extracted rules: `GET /api/projects/{project_id}/rules?module_path=...` needs no run and suits hover or
gutter annotations. Show `proven: false`, the contract `provenance` and any `limitations`; do not present a
derived rule as verified. These are separate from the Gemini-listed `rules` of a run.

Git import: `POST /api/projects/{project_id}/import-git` with a public `github.com` URL; show `commit_sha`
and the `skipped` list. There is no private-repository support, so never ask the user for a token.

Dependency graph: `GET /api/projects/{project_id}/graph` for a tree view; show `order_complete: false`
prominently, since edges may be missing.

Restore: `POST /api/runs/{id}/versions/{version}/restore` and the checkpoint routes. Show that a restored
candidate is unverified until the new run finishes. `GET .../versions` now also has origins `restore` and
`checkpoint`.

Mainframe: call `GET /api/mainframe/status` and offer the import only when `configured` is true. Never ask the
user for mainframe credentials; they are server configuration.

## Studio

No frontend file was changed. New data to surface: `provenance` in the export, rule status, extracted rules,
repair proposals. `frontend/src/api/types.ts` does not yet list the new optional fields.

## Evaluation

`evaluation/` was not changed. The extended operator names were taken from the v2 requirements. The held-out
file names (which mention rounding and skipped records) were visible in the file listing; their contents were
not opened. A v2 evaluation should use new defects chosen by someone who did not write these operators, run
V1 and V2 under the same budgets, and report exclusions and failures.
