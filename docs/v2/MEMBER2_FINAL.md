# Member 2 final status, integration and demonstration

Companion to [FINAL_ENGINE_HANDOVER.md](FINAL_ENGINE_HANDOVER.md) (benchmark and IBM Z procedures) and
[DEMO_SETUP.md](DEMO_SETUP.md) (laptop setup). "CI" means GitHub Actions on Ubuntu with real Docker.

## Completion matrix

| Requirement | Evidence | State | Waiting on |
|---|---|---|---|
| Studio: import, rules, verification, mutation, evidence, edit, re-verify, approve, reject, export | browser check, CI | validated | - |
| Studio: refresh, run switching, double click, restart during a run, backend outage | browser check, CI | validated | - |
| Studio: AI conversion, repair proposals, contract proposals | disabled without a key, with a reason; backend tests use a fake model | not validated live | key |
| Studio: restoring an earlier candidate version (Review, "Roll back") | backend tests in CI; checked by hand in the browser on the laptop | validated, not in the browser script | - |
| Approval bound to candidate and evidence revision | backend tests, banking validation, browser check | validated | - |
| Connect contract | Connect's own live check, stand-in mainframe, CI: 14 passed, 4 skipped | partly validated: its approve, re-run and deploy steps were skipped | Vaishnavi |
| Dataset, member and USS reading; deployment; JCL; remote Python | stand-in only | not validated on IBM Z | host access |
| Gemini key isolation | tests and workflow; environment has no protection rules yet | code done | Luzain |
| Banking references | ACCTPOST 18/18, INTPOST 12/12 | validated | - |
| Gemini banking conversion | never run | not validated | key |
| Demonstration laptop | no Docker or WSL | not ready | install |

## Integration

Baseline: `member2-final` (`studio-hardened-validation` plus the changes above). `member2-luzain-compat` adds the
two backend fixes from `v2/product-integration` at `fc778a9`: executions are held back for re-verification, and the
evidence seal is checked before the execution state.

Not taken from `v2/product-integration`: its workflow (still reads a repository secret), its
`tools/banking_validation.py` (no re-verification checks), its `deployments.py` evidence digest and one description
string. It also adds benchmark records and `samples/demo`, which are Luzain's to bring over. A plain merge of that
branch conflicts in `db.py`, `governance.py`, `provenance.py` and two test files.

Order:
1. Luzain reviews `member2-luzain-compat` and makes it the baseline, or keeps `member2-final`.
2. Luzain's later backend commits go on top as cherry-picks. Never take the old workflow.
3. Vaishnavi's final extension is merged last (`extension/` does not overlap with Studio or the backend).
4. CI must pass `validate`, `connect` and the browser steps; move the `connect` job to the final extension commit.
5. The `gemini` job runs only from `integration-engine-plus-v2`: fast-forward or merge the baseline into it, review,
   then approve the job. Merging to `main` is the team's decision.

## Last CI results

| Branch, commit | Backend tests | Studio browser | Connect live check |
|---|---|---|---|
| `member2-final` `2d60448` ([run](https://github.com/luzain-sara/VeriShift/actions/runs/52162360293)) | 1663, 0 failed, 3 skipped | 17/17 | 14 passed, 4 skipped |
| `member2-luzain-compat` `4e8d816` ([run](https://github.com/luzain-sara/VeriShift/actions/runs/52162360156)) | 1664, 0 failed, 3 skipped | 17/17 | 14 passed, 4 skipped |

## For Vaishnavi

- Base the extension on the API at `member2-final`; no route or field changed for this.
- `dev/live-check.js`, "USS: read a file", asks for a file that does not exist and expects success. The correct
  answer is `404 mainframe_not_found`; count that as a pass. `tools/connect_check.py` allows only this one failure.
- The four skipped live-check steps have one cause, in the check itself: after `editCandidate` it waits for automatic
  verification, which needs a Gemini key (the edit answers `no_pipeline_registered`). Suggested change, untested: in
  that case call `api.reverify(run.id, <sha of PYTHON>)` before waiting. The backend's explicit re-verification works
  without a key, as `tools/banking_validation.py` shows in CI.
- `verishift.apiBaseUrl` = `http://localhost:8000`, `verishift.studioUrl` = `http://localhost:5173`.

## For Luzain

1. Protect the `gemini` environment (required reviewer, deployment branch `integration-engine-plus-v2`, no admin
   bypass if offered) **before** adding the key there. Never add it as a repository secret.
2. Review `member2-luzain-compat`.
3. Run the benchmark (next section).

## Gemini banking benchmark

On a trusted machine with Docker, from `member2-final`, after DEMO_SETUP's install steps (PowerShell):

```powershell
$env:GEMINI_MODEL = "gemini-3.5-flash-lite"        # the workflow's default
$env:GEMINI_API_KEY = Read-Host "Gemini API key"   # typed, not stored in history
.venv\Scripts\python tools/banking_validation.py --gemini --report .integration/banking-gemini-report.json --out .integration/banking-generated
Remove-Item Env:GEMINI_API_KEY
```

Outputs: the report, and per candidate `<program>.gemini.py` with `.evidence.json`; a repair is separate, as
`<program>.repaired.*`. `programs` in the report are the hand-written references, `generated` is Gemini's. Exit 0:
every final candidate verified. 1: something did not; keep the files, the evidence lists each failing input with both
outputs. 2: Docker or the key is missing. The Linux procedure is in FINAL_ENGINE_HANDOVER.md.

## Demonstration runbook

Start as in DEMO_SETUP.md. Before the audience: `docker info`, the health check, and
`tools/studio_e2e.py` once on the laptop.

### C. Verified reference (needs Docker only)

Say first: "The Python here was written by hand. This shows verification and approval, not AI conversion."

1. New project, folder `samples/banking` (without `candidates`, `suites`, `.md`): 4 files, business rules listed.
2. ACCTPOST with its suite and candidate, **Verify with these test cases**: 17 of 17 match; mutation results.
3. Second run with `amount > Decimal("500.00")` changed to `>=`: 16 of 17, **Accept** disabled with reasons.
4. On the first run: enter a name, **Accept** ("Verified and approved"), **Evidence report**.
5. Edit the candidate and save: approval is gone until it is verified and accepted again.

The hand-run suite is the 17 cases in the file. The 18/18 figure is from the validation script, which adds a
generated case.

Limits: no AI conversion, no repair proposals, no mainframe. Recovery: "backend cannot be reached" → restart
uvicorn; a run interrupted by a restart shows as failed → verify again.

### B. Local AI modernization (needs Docker and a key)

As C, but **Convert Repository to Python** instead of pasting candidates. Do this only after one full rehearsal with
the same model: it has never run. If conversion fails on the day, say so, show the error, and switch to C.
Stand-in mainframe (optional): run `tools/connect_check.py`, or Connect against a backend configured for
`zowe-adapter/test/stack.js`, and call it a stand-in.

### A. Full round trip (needs IBM Z access and a key)

Not available: no authorized system. Procedure in FINAL_ENGINE_HANDOVER.md, "Authorized IBM Z". Do not present
the stand-in as this path.
