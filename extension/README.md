# VeriShift Connect

Use VeriShift's COBOL-to-Python modernization from inside VS Code.

## What you need

- A running VeriShift backend (default `http://localhost:8000`).
- For translation and verification: a backend with a Gemini key and Docker.
  Without them you can still save, view, compare and reject runs.

## Install

This is version 0.5.0. The `.vsix` file is not kept in Git, so build it from
this folder:

```powershell
npm ci
npm run package
code --install-extension verishift-connect-0.5.0.vsix --force
```

Then run **Developer: Reload Window**.

## Start the backend

The [repository README](../README.md) has the full instructions. In short, from
the repository root, with Python and Docker installed:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r backend/requirements.txt -r backend/requirements-core.txt
cd backend
..\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

- **Gemini:** set `GEMINI_MODEL` and `GEMINI_API_KEY` in the backend's terminal
  before starting it. The backend does not read a `.env` file, and the
  extension never needs the key.
- **Mainframe:** set `VERISHIFT_ZOSMF_URL`, `VERISHIFT_ZOSMF_USER`,
  `VERISHIFT_ZOSMF_PASSWORD` and `VERISHIFT_ZOSMF_ALLOWED_DATASETS` in the same
  place. It needs a z/OS system with z/OSMF.
- **Job workflows:** the backend branch must have the workflow routes. Compare,
  repair and review need `feature/workflow-infrastructure` at `aaacd88` or later.

## Try it without a backend

`npm.cmd run mock-backend` starts a pretend backend on port 8000. Nothing it
shows is real. In PowerShell use `npm.cmd`, not `npm`, if scripts are disabled.

## Using it

1. Open the **VeriShift** view in the Activity Bar.
2. Right-click a `.cbl`, `.cob` or `.cobol` file and choose
   **Modernize with VeriShift**. Choose a test suite: a JSON list such as
   `[{"id": "T-1", "stdin": "World\n"}]`.
3. Expand a run to see its progress, sources and results.
4. Right-click a run to act on it (see **Actions on a run** below).
5. The **VeriShift Mainframe** side bar has **Data Sets**, **USS** and **Jobs**.
   Click a member or a USS file to read it. Older backends without the
   read routes offer to copy a member into the "Mainframe preview" project
   instead, and cannot show USS files. A job expands to its output files. USS, jobs and
   deployment need a backend with the Zowe adapter's deployment routes.
6. Right-click an accepted run and choose **Deploy to USS...**. You confirm
   twice: to plan, then to upload. **Deployment History...** checks the file
   again or runs a test case. The backend chooses the folder name.
7. With a v2 backend, right-click a project to import dataset members from a
   mainframe. The backend holds the mainframe credentials.

After **Edit Python**, change the copy and click the upload button at the top
right of the editor. The old results are cleared and the new version has to be
verified again.

## Actions on a run

These are for a single-program run.

| Action | What it does |
|---|---|
| Compare, View Evidence | Shows the COBOL beside the Python, and the backend's verification results |
| Re-run Verification | Asks the backend to verify the current Python again (needs the re-verify route) |
| Suggest Targeted Tests | Shows the backend's suggested test cases without running them |
| Accept, Edit Python, Reject | Records a review decision under the backend's rules |
| Repair Python | Asks the backend for a repair of a verification mismatch |
| Candidate Versions | Lists earlier Python versions; opens, compares or restores one |
| Save, Open in Studio | Copies the run into the workspace, or opens it in Studio |
| Deploy to USS | For an accepted run; see step 6 above |

Connect does not run, verify or judge anything itself for these: the backend
does, and a backend without a route is reported as not supporting the action.
(**Run COBOL Program** is separate: it uses GnuCOBOL on this computer.)

### Repairing one program

**Repair Python** works only when the current verification shows a difference
(the results panel shows its button only then), and needs a backend with the
repair routes and a Gemini key.

1. You confirm that the programs and results may be sent to the model.
2. The proposal opens as a read-only diff. It changes nothing by itself.
3. **Apply and re-verify** stores it as a new version and asks the backend to
   verify it, or **Reject proposal** leaves the Python as it is. An applied
   repair is not accepted: review it as usual.

If the backend reports that the model's quota is used up, Connect says so and
nothing changes.

### Candidate versions

**Candidate Versions** shows each version with where it came from (generated,
repair, edited by a person, supplied by a script, restored). You can open one,
compare two in a read-only diff, or restore an earlier one. Restoring asks
first, deletes nothing, and creates a new version that must be verified again.

## Right-click a COBOL file

**Modernize with VeriShift**, then under **VeriShift Run**: Business Rules and
Evidence, Compare with Python, Verify Equivalence and Open in Studio. These use
the run made from that file.

## Mainframe job modernization

Run **VeriShift: Discover JCL Jobs** (also a button on the Projects and Data
Sets titles) and pick a folder or the mainframe. A graph page shows the jobs,
their programs and copybooks, the order inferred from shared datasets, what is
unresolved, and a manifest.

| Button | What it does |
|---|---|
| Extract to workspace | Copies the files to `modernization/jobs*` with `manifest.json` and `snapshot.json` |
| Run original COBOL on the backend | Uploads them and runs the jobs in the backend's sandbox |
| Modernize with Gemini | The backend sends the COBOL to its model, then runs the Python |
| Preview modernized Python | Runs the stored Python for the same files again, without the model |
| Compare with COBOL | Shows the backend's comparison of a Python run with a COBOL run |
| Candidates and judgement | Lists the candidates, to review, compare, edit or preview one |

Results appear in the **VeriShift Workflow** output. A `scenarios.json` (a list
of `{"id", "datasets", "absent"}`) in the folder offers a choice of input data. The
backend needs the workflow routes (`docs/workflow/API.md`); it runs GnuCOBOL,
so results are not z/OS results. The graph is a preview: the backend's parse is
authoritative. `IF`, procedures and symbols are reported, not evaluated.
Input datasets are not read from the mainframe.

### Compare, repair and review a workflow

A workflow run that says `completed` ran; that does not mean COBOL and Python
match. Connect shows what the backend decides and keeps no approval of its own
(`docs/v2/WORKFLOW_LIFECYCLE_API.md`).

- **Compare with COBOL** uses the newest finished COBOL run of the same snapshot,
  plan and scenario, or offers to run one. Differences open as read-only diffs.
- **Repair** is offered after a mismatch, asks first, and is sent once. Then
  **Re-verify all scenarios** runs what is missing and shows the judgement.
  `awaiting_review` is not success.
- **Review: accept or reject** lists the required scenarios, blockers and earlier
  decisions. **Accept** appears only when the backend says the candidate is
  eligible. An acceptance stops applying as soon as the evidence changes, for
  example after a new run of a required input.
- **Edit Python** opens a copy of one program; **Submit the edit** stores it as a
  new, unverified candidate.

Put every input that must pass into `scenarios.json` before you run: it is
uploaded with the files and the backend requires those inputs for acceptance. An
older backend refuses an upload that contains it.

**Missing is not empty.** `"datasets": {"A.B": ""}` runs with an empty file;
`"absent": ["A.B"]` (dataset names, not DD names) runs with no file at all. With
an input absent the original COBOL may fail, and the backend compares that
failure. **Modernize with Gemini** cannot withhold an input: modernize with
another scenario first.

## Workbench extras

- **Deployment History** lists the deployments of the 20 newest runs.
- Press **F12** on a `COPY` line to open the copybook.
- **View > Output > VeriShift** lists backend requests and errors (no tokens or
  request bodies).
- Press **Ctrl+Alt+F** in a tree to filter the rows that are loaded.

## What is kept between restarts

Your reviewer name, the access token and unsubmitted **Edit Python** copies.
Runs, projects, deployments and jobs are kept by the backend. A mainframe
sign-in test is not kept: run it again.

## If something does not work

| You see | Do this |
|---|---|
| A run fails with "the 10s case time limit ran out" | The computer is busy or Docker is slow: **Re-run Verification**, or set `VERISHIFT_CASE_TIMEOUT` (up to 60) on the backend |
| Backend not reachable | Start the backend; check `verishift.apiBaseUrl` |
| Access token needed | **VeriShift: Set Access Token** |
| This backend has no deployment support | The backend lacks the deployment routes |
| Not deployed | Read the reasons: usually the run is not accepted, or was not really executed |

## Settings

| Setting | Meaning |
|---|---|
| `verishift.apiBaseUrl` | Backend address |
| `verishift.studioUrl` | Studio address (default `http://localhost:5173`) |

If the backend requires a token, run **VeriShift: Set Access Token**. It is kept
in VS Code's secret storage, not in settings.

## Limits

- Projects (v2 backend) can store folders and check
  dependencies, and start a run for one program with its copybooks.
- **Run COBOL Program** runs one program on its own. A program that reads input
  files fails unless those files are there; use the job workflow instead.
- There is no file-transfer panel, and connection profiles are set on the
  backend, not in the extension.
- Against a real mainframe (IBM Z Xplore), only reading has been tried.
  Deployment and job screens are tested with mock responses only.
- Matching outputs do not prove that two programs are equivalent.

## Validation status

As of 29 December 2026: **183 tests passed, 0 failed**, and `npm run lint` is
clean.

**Workflow check.** Connect's code was run over HTTP with real Docker and a
**scripted stand-in instead of Gemini**. On backend `223a1f8` with
`samples/bank-batch` and a seeded rounding defect: compare, repair, re-verify,
accept, lapse of the acceptance, edit and reject. On `aaacd88` with
`samples/conditional-batch` and a deliberately lenient translation: the
no-input runs, the missing-input blocker, repair, re-verify and accept. Dialogs
were answered by a script; it has not been clicked through in VS Code.

**Synthetic repair demonstration.** A hand-made banking program with a
deliberately seeded rounding defect was verified in Docker and repaired from
VS Code: **9 of 10** test cases matched before the repair and **10 of 10**
after. The repair proposal came from a **scripted stand-in, not Gemini**, so it
shows that the steps work, not that a model can find the fix. The test suite and
the defective Python of this demonstration are not in the repository.

Restoring an earlier version is covered by unit tests with mock data only; it
has not been tried in VS Code.

### Pending

- **Live Gemini validation.** Generation and repair with the real model have not
  been validated, because of the API quota.

## Development

```sh
npm ci
npm test          # compile and run the tests
npm run package   # build the installable .vsix
```

## Check against a real backend

With a backend running (not the mock), after `npm run compile`:

```sh
node dev/live-check.js http://127.0.0.1:8000
```

It creates a test project and runs on that backend and records a scripted
approval, so use a throwaway database. Deployment and job checks run only if
the backend reports a `stand-in` mainframe. `SKIP` means the backend lacks a
route or Docker; `FAIL` needs attention.

Last run on 2026-12-28 against `5161dad` (`studio-hardened-validation`), with
real Docker, no AI model and a stand-in mainframe: **20 passed, 0 failed, 0
skipped**. No real mainframe was used, and AI translation was not tested.
