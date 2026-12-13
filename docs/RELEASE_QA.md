# Phase 13 release QA ? 13 December 2026

**Status: Phase 13 validation completed. Recommended for a user-approved demonstration
release checkpoint. Independent benchmark and full evaluation-content audit are complete.**
Nothing has been pushed or merged into main; final QA files remain available for review.

## Branch and provenance

- Release branch: `release/verishift-final`.
- Current committed SHA: `ee1a57aa7327f90656bfd6d75abe22b68b4aa7ae`.
- Validated frontend base/published tip: `c7ef55cfa7cfcdbaa37645e247fac8723a953ce5`.
- Already ancestors: frozen core `f962f562c3cc3d81ec15deb1260af78e580e5811`,
  observability `0ea48033a2b02bd17ac248e67336507f2dbd234f` and earlier backend integration.
- Local and remote main remain `762b98d00c4f427e75e31b325d9b8fea4f9a7a66`.
- `git fetch origin` completed; frontend was clean and matched its remote before integration.
- No merge conflicts. No redundant core merge, reset, force push or main modification.

Missing contributions were cherry-picked, preserving authorship:

| Published contribution | Release commit | Scope |
|---|---|---|
| `4099bfa805543e6bc7dd758043d498b64a61e78e` | `d3f8d489a4887c2b8ea6c6f23c47e636fd5fd0c4` | Windows ACL test path normalization |
| `d96f87ad33a9590a14b82b5fed1a5a0818305e18` | `6da05a6a51775bec8133064dafed3573dab2ee14` | Missing original Member 2 dataset/evaluation assets |
| `df13c3568b8d4aa5e105557a54b7d99154f57f69` | `d5f0fc67aa9691bc11048fdfab45e7ca811adf11` | Corrected reference overflow behaviour |
| `02ff526db76ae35a39d14ae0507e21e88ff28864` | `ee1a57aa7327f90656bfd6d75abe22b68b4aa7ae` | Independent evaluator and owner handoff |

`git cherry HEAD origin/integration` and the Member 2 branch report patch-equivalent
contributions already present. Frozen dataset/reference/defect files were verified against Member 2's published blobs.
The independent evaluation harness was subsequently corrected as documented below. Cherry-picks
are patch-equivalent, not new ancestry for the original contribution commit objects.

`git diff c7ef55c HEAD -- backend/app frontend` is empty: approved frontend, production
backend and frozen core interfaces were not overwritten. The original core worktree HEAD
remains frozen. Its pre-existing untracked schema materializations dated 12 December were
not changed or staged. Its existing Python 3.11 environment was used read-only; compilation
outputs were directed into this worktree's ignored QA directory.

## Regression results

Python **3.11.18**, existing `venv-app` dependencies; `pip check` passed.

- Complete `backend/tests`: **827 backend tests passed, 5 skipped, 0 failures/errors**. The final combined run
  added **19 evaluation-harness tests**: **846 passed, 5 skipped**, 851 collected, **72.33 seconds**. One Starlette/httpx deprecation warning.
- All **13 real Docker tests passed, 0 skipped**. An XML assertion explicitly rejected
  skipped/failing/error Docker cases; unavailable Docker cannot count as validation.
- Corrected `test_case_folder_and_its_input_files_are_granted_without_following_links`
  passed. ACL module: 12 passed, 1 skipped (Windows symlink privileges unavailable).
- Other skips: three additional symlink tests; one optional migration against a
  pre-existing development database. No production database was substituted for that fixture.
- Frontend: **108 passed**, 8 files, 17.24 seconds; typecheck, production build and audit
  passed. Audit: **0 vulnerabilities**, 154 dependencies.
- Vite warns about Monaco's large bundle; no build failure. No dependency upgrades made.
- Backend/tools compilation and `git diff --check` passed.

Backend used a unique `.integration/phase13/pytest-<uuid>` basetemp and a JUnit artifact.
No genuine test failure was suppressed. The isolated review QA script initially had two
incorrect assertions (an extra nested report field and a guessed no-pipeline response);
only that local script was corrected to the actual frozen schemas/response. Product code
was unchanged.

## Real Docker

Windows-host Python client ? Docker Desktop Linux containers, WSL 2 kernel. Server
29.10.1, linux/amd64. This is **not native Linux-host validation**.

Both expected image tags were absent when QA began and were rebuilt successfully:

- COBOL image: `sha256:25b4466976d56c560d0aec5ed10bafdb7c0509115f6c12a889fd5cb699824038`
- Python image: `sha256:abcfc943e968a2bd3a33f130a3f727d48076b78d773cb788153bbcc0cbccfd5b`

```powershell
docker build -t verishift-cobol:latest sandbox/cobol
docker build -t verishift-python:latest sandbox/python
```

| Test | Outcome | Seconds |
|---|---|---:|
| `test_cobol_hello` | passed | 1.485 |
| `test_python_hello` | passed | 1.241 |
| `test_python_no_network` | passed | 1.238 |
| `test_python_timeout` | passed | 2.874 |
| `test_stdout_flood_is_bounded_and_flagged` | passed | 1.064 |
| `test_output_file_written_and_bounded` | passed | 1.020 |
| `test_batch_cobol_compiles_once_and_runs_cases` | passed | 2.893 |
| `test_batch_case_timeout` | passed | 2.794 |
| `test_root_filesystem_is_read_only_and_user_is_not_root` | passed | 0.996 |
| `test_program_can_update_and_append_to_an_input_file` | passed | 0.952 |
| `test_subfolders_the_program_creates_are_cleaned_up` | passed | 1.072 |
| `test_src_stays_read_only` | passed | 0.966 |
| `test_unreadable_declared_output_is_reported_not_dropped` | passed | 1.147 |

Coverage includes UID 10001, read-only root/source, no network, timeouts, batch execution,
bounded stdout/files, writable input mounts, unreadable-output reporting and nested cleanup.
Containers: **0 before, 0 after**. Sandbox temp folders: **same 2 before/after, 0 new**.
The pre-existing names were `verishift-c4cre0tw` and
`verishift-qa-00831c61818941ba9be01e8a2ee55b81`. They were preserved. Windows 8.3/long paths
were normalized with `normcase(realpath)` before comparing inventories.

## Production application and isolated API writes

Existing backend `/api/health`: ok, Docker available 29.10.1. Frontend root: HTTP 200.
Existing servers were reused; no duplicate application servers started.

15 read-only headless browser captures covered 1920x1080, 1440x900, 1280x800, each with
empty and locally populated example Home, run 4 workspace/evidence and failed run 3.
Zero console/runtime errors, horizontal overflow or attempted mutating requests. All
captures showed actual Docker Connected health. UI remained unchanged by this release phase.

Production currently has **six** runs (IDs 1?6), rather than the four described by the brief.
All six were preserved. The full run/review snapshot hashes before and after isolated QA
were identical: `3608e6633a29b06dbe08b6485ee488a32e705178e9d270d23c5a7a2208d8b67a`.
Run 4 has no reviews and remains awaiting human review.

Actual FastAPI routes were exercised through TestClient with a separate temporary SQLite
DB. Existing run 4 evidence was imported and bound to the isolated run only to test API
eligibility; this is **not new execution evidence**. No production write was made.

- Isolated creation: 201; existing-evidence import: 200.
- Accept: **201**; export: **200**, latest decision approve.
- Reject: **201**.
- Edit candidate: **200**, evidence cleared and needs_changes persisted.
- No pipeline was configured in the isolated process, so reverification correctly returned
  `no_pipeline_registered`; no Gemini or program execution occurred.
- Accept after edit: **409**; persisted review sequence approve/reject/needs_changes.

Existing automated tests also cover registered reverification callbacks, stale suite/hash
rejection, persistence and mock pipeline execution; those are not real Gemini experiments.

## Evidence categories and completed independent benchmark

1. Historical retained-candidate replay: 10/10 to 14/14 matches, four generated tests,
   same six core mutants, 0/6 to 4/6 killed. Historical evidence, not rerun in Phase 13.
2. Production run 4: 10/10 executed matches, 2/6 core mutants killed (33.3%), zero generated
   tests, 2/6 usable Python mappings, no reviews. Inspected read-only; zero new Gemini calls.
3. Newly reproduced independent benchmark: **2/6 detected (33.33%) with the original 10
   tests ? 4/6 (66.67%) with the frozen strengthened 14; +33.33 percentage points**.
   Both independent execution-error counts are **zero**. These independent defect variants
   are a different set from the historical core mutants despite the coincident final 4/6.

| Independent defect | Original 10 | Strengthened 14 |
|---|---|---|
| D-001 penalty threshold | Undetected | Detected |
| D-002 penalty amount | Detected | Detected |
| D-003 interest divisor | Detected | Detected |
| D-004 rounding | Undetected | Undetected |
| D-005 negative-balance validation | Undetected | Undetected |
| D-006 skipped zero-balance record | Undetected | Detected |

The user directly authorized final evaluation-only access, resolving the earlier approval
review block. Assets were not exposed to Gemini, generation or core tuning. The final
content audit includes the previously restricted reference and evaluation assets.

The two suite files are byte-identical copies from the original read-only handoff archive.
Their canonical hashes match its declared hashes and the existing core hash function:

- Initial: `a2e7ab070568491c10fbe7aa3a9300dfd6a21636f521687e38b6438e4df55457`.
- Strengthened: `19d929207d1dfb714fe8bf35e4c562460e19e6dc0f229588bebbd88297a5aabf`.

Every seeded defect, source, reference and dataset file matches the published Member 2
commit, with worktree CRLF and executed-source LF hashes recorded separately. Neither
frozen suites nor business logic were modified to improve results.

The supplied harness needed corrections: whole-repository mounts, flattened inputs/END
boundaries, assumptions that suite IDs equal loan IDs, and absent reference prevalidation.
It now reuses the authoritative sandbox with per-case inputs and bounded resource usage.
All evaluated programs ran only in Docker; core interfaces/executor logic were unchanged.

The reference first matched **all exact channels on 56 comparisons / 46 unique case IDs**:
10 initial, 14 strengthened, 20 independent reference and 12 held-out cases. The original
ten appear in both frozen suites; this independently reproduces the published 42-case
reference check and adds four generated cases. Reference validation passed before defects ran.

Independent scoring uses the same explicit **ordered-exact-RESULT-v1** policy for both
suites: exact ordered RESULT lines (including numeric spelling), stderr and output files.
Prompts and batch-count summary formatting are unscored because all six published defects
share those unrelated transcript differences. Strict full-channel comparisons therefore
flag all six on initial inputs; those flags are retained but are **not six semantic kills**.
No execution error/truncation is a detection and all six stay in the denominator. The frozen
core ComparisonPolicy/historical exact-policy experiment was not changed.

New D-001 witness: `G-a29b89e65820b80d`, days=30, COBOL penalty 0.00 versus defect 500.00.
New D-006 witnesses: `G-adb42d1b43efadd6` and `G-0da83e307970480f`; each expects a
zero-balance RESULT that the defect omits. Complete inputs and output witnesses are retained.

Measured duration: **276.547 seconds**, **256 case executions / 4 COBOL compilations**,
summed sandbox durations **269.247 seconds**. Configured wall budget: 900 seconds;
case timeout 10 seconds, compile timeout 60 seconds. These are distinct measured/configured
values. Gemini requests: **0**. All executions were nontruncated, exit 0, real Docker.
No new leftover containers or sandbox temp directories; immutable assets unchanged.

A reporting-only correction computes the percentage-point gain directly from counts
(33.3333), rather than subtracting rounded rates (33.3334). `report_postprocessing`
records both values and executed/reproduction harness fingerprints. Execution evidence,
statuses and witnesses were not modified or rerun for this arithmetic correction.
Git line-ending validation was also made portable while retaining exact published blobs
and executed-source content checks; its regression tests are part of the 19-test harness suite.

See [full benchmark report](../evaluation/final/README.md), `evaluation/final/results.json`,
`manifest.json`, `status.json`, `artifact-manifest.json` and all 20 `raw/*.json` batch records.
These are reproducible evaluation artifacts, not logs from a fake runtime or new live Gemini.
The original `evaluation/results.json` remains Member 2's separate combined-suite report.

## Release hygiene

The complete tracked release diff against origin/main was reviewed by path/category:
core pipeline, Gemini gateway, backend/API/SQLite, Docker sandbox, three frontend pages,
datasets/reference/evaluation, tests, setup/demo and technical docs are included.

The complete tracked and unignored release text scan, including all evaluation files,
reference source, benchmark raw records and final QA documents, found **zero API-key-shaped
values/private-key markers** and no forbidden artifact paths. No evaluation-content
exclusions remain. The scan records filenames/line numbers only if a finding occurs,
never secret values. Heuristic pattern scanning is not a proof that every possible secret
is absent; actual ignored credential files were never read.

No forbidden tracked .env, virtualenv, node_modules, database, executable, bytecode, log,
.integration directory or TypeScript cache paths were found. `.env.example` is intentionally
tracked; actual `.env`, local database, node_modules, dist and .integration paths are ignored.
Credentials were never inspected or printed. No staging or pushing was performed after QA.
Ignored raw logs, JUnit, inventories, screenshots and isolated SQLite fixtures remain under
`.integration/phase13/`; none are part of the release diff.

## Files changed after the integration commits

- `README.md`: accurate Windows-native image builds, Node requirements, unique regression
  temporary directory guidance, evidence separation and release report link.
- `docs/DEMO_SCRIPT.md`: read-only existing-production demo route and historical guidance label.
- `docs/RELEASE_QA.md`: this report.
- `evaluation/independent_docker_evaluation.py`: necessary evaluation-only harness corrections.
- `evaluation/test_independent_docker_evaluation.py`: 19 synthetic/transcript/integrity checks.
- `evaluation/final/`: completed benchmark report/status/results, immutable input copies,
  source/suite/artifact manifests, release-validation summary and 20 raw Docker batches.
  The artifact manifest enumerates every retained evaluation output and SHA-256.

No product features, frontend redesign, backend scheduling or frozen schema changes made.
No automatic push or merge into main. **No remaining Phase 13 execution blocker**. Ready
for user review, checkpoint and a demonstration release decision. The remaining limitations
are explicit: D-004/D-005 undetected, a six-defect sample, Windows/WSL2-backed Docker rather
than native Linux-host validation, four Windows symlink skips plus optional legacy-DB skip,
Starlette deprecation/Monaco bundle warnings, and the root README no-auth/sandbox disk-limit/
one-writer constraints. Passing tested inputs is not proof of full behavioural equivalence.

## Commands for user review and eventual publication

These are instructions only, not executed. Final QA changes are uncommitted. Review the
combined changes and staged content before creating and publishing the checkpoint:

```powershell
Set-Location 'C:\Users\Luzain Sara\Documents\VeriShift-integration'
git switch release/verishift-final
git status --short
git diff --check
git add -- README.md docs/DEMO_SCRIPT.md docs/RELEASE_QA.md evaluation/independent_docker_evaluation.py evaluation/test_independent_docker_evaluation.py evaluation/final
git diff --cached --stat
git diff --cached
git commit -m "test(release): validate frozen independent Docker benchmark"
git push -u origin release/verishift-final
```

After successful benchmark/complete audit and explicit approval to merge main, with a
clean release working tree and no newer remote main divergence:

```powershell
git fetch origin
git switch main
git pull --ff-only origin main
git merge --no-ff release/verishift-final -m "Merge validated VeriShift final release"
git push origin main
```

If remote main has new changes, stop and inspect/revalidate the combined release rather
than treating these commands as unconditional approval. No force push is needed.
