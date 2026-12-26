# Implementation and contract-change log (Member 2)

## 25 December 2026

Storage (additive, applied at startup; no column or table is dropped):
- New tables `projects`, `snapshots`, `snapshot_files` (update triggers block changes), `target_versions`,
  `rule_contracts`, `repair_proposals`.
- New columns on `runs`: `project_id`, `snapshot_id`, `module_path`, `source_map`, `candidate_version`.
- New columns on `reviews`: `candidate_sha256`, `suite_sha256`, `candidate_version`, `snapshot_id`.
- To roll back, run the previous code on the same database: it ignores the new tables and columns.
  Back up the database first if that matters.

Contract (see [API_V2.md](API_V2.md)):
- New `/api/projects` routes and `/api/runs/{id}` version, rule, proposal and repair routes.
- `POST /api/runs`: `cobol_source` may be replaced by `project_id` + `snapshot_id` + `module_path`.
- Optional `expected_candidate_sha256` on review and candidate edit.
- Approvals for a replaced candidate or suite are no longer reported as current.
- Run/Review/CandidateEdit additions live in `app/schemas_v2.py` because the shared schema is pinned.

Decisions:
- Extended mutation operators (arithmetic, boolean, rounding) are off unless
  `VERISHIFT_EXTENDED_MUTATIONS=1`, so the validated v1 mutant set does not change.
- Contracts are trusted only when submitted by a person.
- A repair that changes more than max(20, half) of the candidate's lines is refused.

Deferred: Git URL import, checkpoints/restore route (history is kept and readable), automatic contract
derivation from COBOL, Zowe connector, record-filter mutations, cancellation.

### Test results for this milestone

`python -m pytest backend/tests evaluation/test_independent_docker_evaluation.py` (Windows 11, Python 3.11.9):
**926 passed, 14 skipped, 0 failed.** Skipped: 13 real Docker tests ("docker not found") and 1 migration test
that needs a pre-existing developer database. Not run: frontend tests (no frontend change), Docker, GnuCOBOL,
live Gemini.

## Milestone 2: deterministic rule extraction

Added `pipeline/cobol_syntax.py` (subset parser) and `pipeline/extraction.py` (rules and contract derivation),
`GET /api/projects/{project_id}/rules`, `GET /api/runs/{id}/extracted-rules`, `provenance.extraction` in the
export, an optional `when` on `rounded_product` and `sum` contracts, and development fixtures in
`samples/v2/rules/`. Extracted rules are not fed to Gemini, so translation behaviour is unchanged.

Decisions: a contract is derived only for the loan protocol and only when the data flow leaves one reading;
otherwise the rule is listed with a limitation. Derived contracts choose test inputs but never expected values.

Limitations:
- A subset parser, not a compiler. It does not validate the program.
- Contracts for general programs are not derived; the contract vocabulary only has the loan fields.
- No checks across `CALL`, no `PERFORM THRU/VARYING`, no subscripts or reference modification, no
  abbreviated combined relations, no `EVALUATE ALSO`; these are reported.
- The derived loan contracts match a hand reading of the source. They have not been checked against GnuCOBOL.
- `samples/v2/rules/*.cbl` have not been compiled.

Test results (same command and machine as milestone 1): **959 passed, 14 skipped, 0 failed**; the 14 skips are
unchanged. Not run: frontend tests, Docker, GnuCOBOL, live Gemini.

## Milestone 3: GitHub repository ingestion

Added `projects/git_source.py`, `POST /api/projects/{project_id}/import-git` and the additive table
`snapshot_origins` (repository, ref, commit SHA). Upload import is unchanged.

Decisions: the HTTPS zip archive instead of `git clone`, because only the sandbox module may start processes
and an archive runs no hooks. The host is fixed to `codeload.github.com`, so a request cannot be aimed at a
local or internal address. No credentials, so no private repositories.

Limitations: GitHub only; public only; submodules and Git LFS content are not fetched; EBCDIC and other
non-UTF-8 sources are skipped and listed; the commit SHA comes from the archive comment written by GitHub and
is not independently verified against the repository.

Checked live once on the development machine: 30 copybooks imported from a public sample repository at a
resolved commit, a repository without COBOL rejected, a missing repository answered `404`.

## Milestone 4: held-out evaluation set

Added `evaluation/v2/`: three programs (one with copybooks), Python references, 24 seeded defects, 12
initial and 51 held-out cases with expected lines, a hash manifest and `run_evaluation.py`. V1 benchmark
files were not changed.

Status: **no evaluation result exists.** Only a consistency check was run on the host (references equal the
hand-derived lines on all cases; each defect differs on at least one held-out case). The COBOL has not been
compiled. Independence is limited (same author as the implementation).

## Milestone 5: reliability and security

`app/security.py`: body limit applied before parsing; without a token, loopback peers and hosts only and no
state-changing requests from foreign web pages; optional bearer token. Repairs can run in the background and be
cancelled. SQLite writers wait 30 s for the lock. Concurrency tests cover competing candidate edits and
imports.

Changed behaviour: a backend reached from another machine now answers `403` unless a token is set; bodies over
16,000,000 bytes get `413`.

Unchanged and still true: no user accounts or roles; reviewer names are self-declared; no rate limiting; one
backend process is assumed (the container semaphore is per process). Gemini calls were already bounded
(2 attempts, 30 s each, token and call budgets).

Results: **1013 passed, 14 skipped, 0 failed**. A temporary local server refused a cross-site post, a foreign
`Host` and a 17 MB body, and accepted a proxy-like request.

## Milestone 6: repository intelligence

`projects/graph.py` and `GET /api/projects/{project_id}/graph`: copy and call edges, cycles, callees-first
order, unresolved references. Static text analysis only; no `CALL` is executed, and modules that call other
programs are still unsupported for translation.

## Milestone 7: restore and checkpoints

`app/checkpoints.py`, a `checkpoints` table, project checkpoint routes and
`POST /api/runs/{id}/versions/{version}/restore`. A restore appends a version, clears evidence, records
`needs_changes` and requests verification; a checkpoint restore is all-or-nothing. Checkpoints cover Python
candidates, not test suites; they are records in the database, not Git commits or tags.

## Milestone 8: z/OSMF connector

`projects/zosmf.py` and `routers/mainframe.py`: status, connection test, allowlisted dataset and member
discovery, and import into the same snapshot store. Read-only; server-side profile; TLS verification; no
redirects; bounded sizes and times.

**Not verified against any mainframe.** All tests use a fake server written from the public API description.
No Zowe CLI, SDK, team configuration or API ML login token support.

## Self-review fixes after milestone 8

Adversarial inputs showed that extraction could produce a 685 MB response (many callers of one paragraph), not
finish within 40 s (a 3000-branch `EVALUATE`) and take 27 s on bare periods; the graph took 29 s when many
programs shared one large copybook. Output limits and linear parsing paths were added (all extraction cases now
under 0.5 s, the graph case 3.7 s). A background repair can no longer be left `generating` by an unexpected error.

Final results: **1039 passed, 14 skipped, 0 failed**. Still not run: frontend tests, Docker, GnuCOBOL, live
Gemini, a real mainframe.

## 26 December 2026: integration readiness

No new product features. Commits on `rach/m2-backend` after `2529261`.

**Robustness defects found and fixed** (regression tests in `backend/tests/test_v2_robustness.py`):

| Reproduction | Root cause | Change |
|---|---|---|
| a run whose test case held an unpaired surrogate made `GET /api/runs` answer 500 for every caller | unserializable text was stored | bodies are checked before parsing: `422 invalid_body` |
| NaN, or a body that was not UTF-8, answered 500 | the validation error echoed the value | same check |
| with `uvicorn --root-path /proxy`, `GET /api/runs` answered 200 without the token | the guard compared the unstripped path | the routed path is compared |
| `Origin: http://[` answered 500 | unhandled `ValueError` | refused |
| a 200 KB upload gave a 100 MB response; a 25 KB upload took 82 s and about 1 GB | unbounded dependency and graph work | hard bounds and reported totals |
| a truncated z/OSMF or GitHub body was accepted; a slow body outlived its deadline | `read(n)` returns short data silently | `projects/net.py` checks length and deadline |
| a case patched in without `stdin` made test proposals answer 500 | missing key | defaults to empty |
| an unexpected error could leave a repair `generating` | no catch-all on the synchronous path | the attempt is marked failed |

**Contract:** `app/contract.py` publishes response shapes, error codes and authentication in `docs/openapi.json`
without changing behaviour; `backend/tests/test_v2_contract.py` calls every route against it.
[INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md) is new. v2 run routes now report an unknown run as
`run_not_found`; v1 routes are unchanged.

**Evaluation:** results record execution mode, compile status, errors, hashes, mutation outcomes, timings and
a declared model; independently authored defects are reported separately. The dataset files are unchanged;
`manifest.json` no longer hashes the runner, whose hash each results file records.

**Handoff:** [HANDOFF.md](HANDOFF.md) is the runbook. New scripts `tools/v2_compile_check.py` and
`tools/v2_live_repair.py`; `tools/v2_project_run.py` can take another source folder and suite and save the
export.

**Test results:** 1127 passed, 14 skipped, 0 failed (13 Docker tests, one migration test). The scripts were
exercised against stand-in sandbox and Gemini doubles only. The Vite dev proxy was run against the backend
without Docker or Gemini. Still not run: Docker, GnuCOBOL, live Gemini, a real mainframe, frontend tests.

## Generic programs, line contracts, record filters (2026-12-26)

**Root cause:** orchestration and repair always used the loan protocol, and candidate validation required loan
output markers. Execution and comparison were already generic.

**Changes:** `stdin-stdout-v1` translation path; `line_decision` and `line_value` contracts with deterministic
derivation (`pipeline/line_contracts.py`, `pipeline/line_derivation.py`); extended mutation operators
`filter_removal` and `filter_negation` (opt-in as before; parsing guards are skipped). No executor, sandbox,
frontend or frozen dataset changes.

**Test results:** 1180 passed, 16 skipped, 0 failed, with test doubles for Gemini and execution. Not run: Docker,
GnuCOBOL, live Gemini.

## Final Member 2 sprint (2026-12-26)

Line contracts for `EVALUATE`, nested `IF`, arithmetic verbs and nested expressions; gap tests and test
proposals for `ACCEPT`/`DISPLAY` programs; repair context; Gemini usage records; run cancellation; checkpoint
suite restore; dependency explanations; opt-in rate limit; run-list paging. No Zowe adapter (see API_V2.md).
No executor, sandbox, frontend or frozen dataset changes.

**Test results:** 1193 passed, 16 skipped, 0 failed, with test doubles for Gemini and execution. Not run:
Docker, GnuCOBOL, live Gemini, a real mainframe.

**QA pass (2026-12-26):** fixed two false contract violations (`DISPLAY` to a shared line; a `MOVE` constant
rounded instead of truncated), extraction losing every rule on some pictures, thinking tokens missing from cost,
an unrecorded request on budget expiry, and the cancellation guard hiding `BatchExecutor`. 1197 passed,
16 skipped, 0 failed (test doubles).

