# VeriShift Connect

Use VeriShift's COBOL-to-Python modernization from inside VS Code.

## What you need

- A running VeriShift backend (default `http://localhost:8000`).
- For translation and verification: a backend with a Gemini key and Docker.
  Without them you can still save, view, compare and reject runs.

## Install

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
- **Job workflows:** the backend branch must have the workflow routes. On
  2026-12-28 they were on `feature/workflow-infrastructure`.

## Try it without a backend

`npm.cmd run mock-backend` starts a pretend backend on port 8000. Nothing it
shows is real. In PowerShell use `npm.cmd`, not `npm`, if scripts are disabled.

## Using it

1. Open the **VeriShift** view in the Activity Bar.
2. Right-click a `.cbl`, `.cob` or `.cobol` file and choose
   **Modernize with VeriShift**. Choose a test suite: a JSON list such as
   `[{"id": "T-1", "stdin": "World\n"}]`.
3. Expand a run to see its progress, sources and results.
4. Right-click a run to compare, view evidence, accept, edit, reject or open
   it in Studio. **Re-run Verification** needs a backend with the re-verify route.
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

Results appear in the **VeriShift Workflow** output. A `scenarios.json` (a list
of `{"id", "datasets"}`) in the folder offers a choice of input data. The
backend needs the workflow routes (`docs/workflow/API.md`); it runs GnuCOBOL,
so results are not z/OS results. The graph is a preview: the backend's parse is
authoritative. `IF`, procedures and symbols are reported, not evaluated.
Input datasets are not read from the mainframe. Connect shows no parity
comparison or repair.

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
- Mainframe screens are tested with mock responses only, never against a real
  mainframe.
- Matching outputs do not prove that two programs are equivalent.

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
