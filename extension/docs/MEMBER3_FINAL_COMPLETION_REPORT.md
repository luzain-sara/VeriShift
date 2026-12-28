# Member 3 final completion report

28 December 2026. VeriShift Connect 0.5.0, branch `feature/connect-jobs`.

## 1. Work completed

- Earlier round (committed): polling, Preview and packaging fixes, documents.
- This round (not committed): a dataset and member picker, "Save to Workspace",
  sequential dataset handling, `kind: "data"` import, two import fixes (JCL kept
  in a source library, DOS end-of-file byte) and certificate ignore rules.

## 2. Files changed (all in `extension/`)

| Area | Files in this round |
|---|---|
| New code | `src/commands/pickMembers.ts`, `src/services/datasets.ts`, `src/services/memberFile.ts` |
| Changed code | `package.json`, `src/api/projects.ts`, `src/commands/jobs.ts`, `src/commands/mainframe.ts`, `src/models/project.ts`, `src/services/discovery.ts`, `src/services/workflow.ts`, `src/views/MainframeProvider.ts` |
| Tests | `src/test/mainframeFeatures.test.ts` (new), `fakeVscode.ts`, `mainframe.test.ts`, `workflowRun.test.ts` |
| Safety | `.gitignore`, `.vscodeignore` |
| Documents | `docs/SEQUENTIAL_DATA_CONTRACT.md`, `docs/ZXPLORE_APPLICATION_MAP.md` (new), `docs/IBM_ZXPLORE_BANKING_DISCOVERY.md`, this report |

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
| `npm test` | 144 passed, 0 failed |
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

## 7. IBM Z Xplore

Live, read only, backend `dca4fe6`:

| | `MASTER.LEDGER` | `INPUT(FNAMES)` |
|---|---|---|
| Format | PS, FB 80 | PO-E, FB 80 |
| Bytes, records | 560, 7 | 4000, 50 |
| SHA-256 (live, saved, stored) | `49102451...604a` | `c8ae6396...9bdc` |
| Data-only import | `snapshot: null`, not runnable | same artifact set |

- In real VS Code (scripted): picker and job graph, Save to Workspace on a source
  member and on `MASTER.LEDGER`, and Import from Mainframe of both as data.
- Errors against the live backend: 403, 404, 422 and an unreachable address each
  give a clear message.
- **Read only:** the new code only reads from the mainframe; its one POST stores
  into the local backend. Older Deploy and job commands can upload and submit,
  after a confirmation, only with a backend set up for that. The direct z/OSMF
  connector used here reports `deploy: false`.
- No program found on Z Xplore can be run by VeriShift (`ZXPLORE_APPLICATION_MAP.md`).
- The IBM Z Open Editor sample imports, but the backend cannot run its JCL.

**TLS: independent verification is BLOCKED.** Certificate and hostname checking
are on, and wrong-name, untrusted, expired and changed-authority certificates are
rejected. The authority was trusted on first use; no IBM or instructor
fingerprint is available. The server certificate has no SAN (matched by common
name) and only the authority is pinned.

**Demo:** `bank-batch`. Its recorded (not fresh) Gemini Python passes Preview with
total 40787.50.

## 8. Git

- Code and documents: commit `b7916dd`, on top of `138565f`.
- First report: `412a511`. This update and the check-script fix: the commit after it.
- The push to `origin/feature/connect-jobs` was authorised by Member 3.
- The work of this round is local, waiting for approval.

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
- **Member 2:** workflow execution from imported data artifacts.
- **Member 3:** ask the instructor or IBM for the authority fingerprint.

## 10. Blockers

| Blocker | Owner |
|---|---|
| Live Gemini pending | Member 1 |
| Certificate identity not independently verified | Instructor or IBM Z Xplore support |
| Imported data cannot be run | Member 2 |
| Reuse terms for Z Xplore source not confirmed | Team |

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
| 18 | Mainframe support | Partially: browse, discovery, save and data import verified live; data cannot be run yet |
| 19 | VSIX package | Completed and verified |
| 20 | Tests and documentation | Completed and verified |

**16 of 20 verified (80%)**, 2 partial, 2 implemented but not verified.

## 11. Next steps

1. Approve the commit, then send Member 1 the message below.

> Luzain, please test `feature/connect-jobs` (latest) with your Gemini backend:
> **Discover JCL Jobs** on `extension/samples/bank-batch`, **Modernize with
> Gemini**, then **Preview**. Expected: "generated by the backend model", the same
> candidate hash in both, total 40787.50.
