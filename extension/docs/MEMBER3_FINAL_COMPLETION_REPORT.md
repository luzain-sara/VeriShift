# Member 3 final completion report

28 December 2026. VeriShift Connect 0.5.0, branch `feature/connect-jobs`.

## 1. Work completed

- Reviewed the outstanding changes and the polling code, and fixed what was found.
- Tested the extension in real VS Code against the backend at `0ca6ce5`, with
  real Docker and no Gemini key.
- Rebuilt the VSIX, installed it in a clean VS Code profile and checked it starts.
- Updated the README, changelog, banking inventory and Z Xplore report.

## 2. Files changed (all in `extension/`)

| Area | Files |
|---|---|
| API check script | `dev/live-check.js`: no mainframe now counts as skipped, not failed |
| Code | `src/commands/jobs.ts`, `src/commands/pair.ts`, `src/services/workflow.ts`, `src/views/RunSourceProvider.ts` |
| Tests | `src/test/workflowRun.test.ts`, `src/test/pair.test.ts`, `src/test/jobGuard.test.ts` (new) |
| Safety | `.gitignore`, `.vscodeignore` |
| Documents | `README.md`, `CHANGELOG.md`, `docs/BANKING_WORKFLOW_INVENTORY.md`, `docs/IBM_ZXPLORE_BANKING_DISCOVERY.md`, this report |

## 3. Bugs found and fixed

| Problem | Fix |
|---|---|
| Preview never found earlier Python (timestamp in the upload) | Fixed in `138565f` |
| One dropped connection ended the watch on a workflow run | Retries; after three failures it names the run |
| The same, while generating Python beside a program | Retries |
| Each Preview opened unsaved Python files | Read-only documents |
| Two job graph tabs could start runs together | One shared guard |
| A personal `zowe.config.json` would have been packed into the next VSIX | Excluded from the VSIX and Git |

## 4. Tests

| Check | Result |
|---|---|
| `npm test` | 128 passed, 0 failed |
| `npx tsc -p ./` | no errors |
| `npm run lint` (unused code) | no errors |
| `npm run package` | built; no Zowe, source or test files inside |
| Install the VSIX, open VS Code | installed, activated, both sidebars shown |

ESLint is not set up; the lint script is TypeScript's unused-code check.

**In real VS Code:**

- Job graph, run, Preview twice, Preview refused after the data changed,
  Modernize without a key (backend 503).
- Single program with hand-written Python (`ACCTPOST`): **Verify my own Python**,
  Compare, evidence, Accept, Edit and submit, Re-run Verification, Reject.
- The first verification of the edited copy reported `failed`: two test cases hit
  the backend's 10-second sandbox limit on this computer. Re-run gave 17 of 17.
- Driven by a script through VS Code's debugging port, not by hand.

**Final round, same day:**

| Check | Result |
|---|---|
| Open in Studio | VS Code opened the browser at the configured Studio address. Separately, the Studio from `0ca6ce5` showed a run at `/#/runs/1`, the link Connect builds (headless browser) |
| Deploy to USS without a mainframe | Refused: "Deployment is not available", naming the missing settings |
| Empty COBOL file | "The COBOL file is empty" |
| Backend stopped, then started | "Cannot reach the backend ... Is it running?", then connected again |
| Invalid backend address | Refused with the setting to check |
| `node dev/live-check.js` (API contracts) | 10 passed, 0 failed, 1 skipped (deployment: no mainframe) |
| VSIX installed in a clean profile | Activated; both sidebars shown |

**Not checked:** a successful deployment, mainframe screens with a real system,
and the retry after a dropped connection during a run (automated test only).

## 5. VSIX

`extension/verishift-connect-0.5.0.vsix` (not stored in Git; `npm run package`).

## 6. Banking verification

The samples are `extension/samples/bank-batch` (this branch) and
`samples/workflow/banking` (on `feature/workflow-infrastructure`).

| | `bank-batch` | `banking` |
|---|---|---|
| COBOL run | total 40787.50 | three scenarios match the expected return codes; rejects listed only when `POST` returns 4 |
| Preview | recorded Gemini Python, submitted again; same outputs as COBOL | **hand-written** Python; same outputs as COBOL |
| Live Gemini | not tested | not tested |

The last session re-ran one `banking` scenario (one rejected record); the other
two were run earlier the same day.

## 7. IBM Z Xplore and Zowe

Nothing retrieved. The Zowe CLI is now installed, but the config has no host, and
no public source gave one. See `IBM_ZXPLORE_BANKING_DISCOVERY.md`.

## 8. Git

- Code and documents: commit `b7916dd`, on top of `138565f`.
- First report: `412a511`. This update and the check-script fix: the commit after it.
- The push to `origin/feature/connect-jobs` was authorised by Member 3.

### Install

```powershell
cd extension
npm ci
npm run package
code --install-extension verishift-connect-0.5.0.vsix --force
```

## 9. Needed from others

- **Member 1:** run **Modernize with Gemini** and **Preview** on `bank-batch`.
- **Member 1 / Member 2:** merge the backend branches.
- **Whoever owns mainframe access:** a z/OS host with z/OSMF and read access.

## 10. Blockers

No Gemini key, no mainframe connection, no confirmed reuse terms for Z Xplore.

## Member 3 plan: 20 tasks

| # | Task | Status |
|---|---|---|
| 1-3 | Extension, TypeScript structure, backend APIs | Completed and verified |
| 4-6 | Activity Bar, commands, right-click actions | Completed and verified |
| 7 | Project explorer | Partially implemented: no separate views for COBOL files, Python, evidence or review history |
| 8-9 | Start modernization, show progress | Completed and verified (without live Gemini) |
| 10 | Open generated Python | Completed and verified with stored Python |
| 11 | COBOL and Python comparison | Completed and verified |
| 12 | Business-rule results | Implemented, not verified (needs the AI model) |
| 13-14 | Evidence, mutation results | Completed and verified |
| 15 | Targeted test results | Implemented, not verified (no suggestions returned) |
| 16 | Accept, Edit, Reject | Completed and verified |
| 17 | Open in Studio | Completed and verified |
| 18 | Mainframe support | Blocked by external dependency |
| 19 | VSIX package | Completed and verified |
| 20 | Tests and documentation | Completed and verified |

**16 of 20 verified (80%)**, 1 partial, 2 implemented but not verified, 1 blocked.

## 11. Next steps

1. Send Member 1 the message below.
2. Optional: connect Zowe, as described in the Z Xplore report.

> Luzain, please test `feature/connect-jobs` (latest) with your
> Gemini backend: **Discover JCL Jobs** on `extension/samples/bank-batch`,
> **Modernize with Gemini**, then **Preview**. Expected: "generated by the backend
> model", the same candidate hash in both, total 40787.50.
