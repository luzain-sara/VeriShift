# VeriShift Connect

Use VeriShift's COBOL-to-Python modernization from inside VS Code.

## What you need

- A running VeriShift backend (default `http://localhost:8000`).
- For translation and verification: a backend with a Gemini key and Docker.
  Without them you can still save, view, compare and reject runs.

## Install

```powershell
code --install-extension verishift-connect-0.3.0.vsix --force
```

Then run **Developer: Reload Window**.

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
   Click a member or a USS file to read it. Backends without the read
   routes ([docs/API_REQUESTS.md](docs/API_REQUESTS.md)) offer to copy a member
   into the "Mainframe preview" project instead, and cannot show USS files. A job expands to its output files. USS, jobs and
   deployment need a backend with the Zowe adapter's deployment routes.
6. Right-click an accepted run and choose **Deploy to USS...**. You confirm
   twice: to plan, then to upload. **Deployment History...** checks the file
   again or runs a test case. The backend chooses the folder name.
7. With a v2 backend, right-click a project to import dataset members from a
   mainframe. The backend holds the mainframe credentials.

After **Edit Python**, change the copy and click the upload button at the top
right of the editor. The old results are cleared and the new version has to be
verified again.

## What is kept between restarts

Your reviewer name, the access token and unsubmitted **Edit Python** copies.
Runs, projects, deployments and jobs are kept by the backend. A mainframe
sign-in test is not kept: run it again.

## If something does not work

| You see | Do this |
|---|---|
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

Last run on 2026-12-27, with real Docker, no AI calls and a stand-in mainframe:

| Backend branch | Passed | Failed | Skipped, because |
|---|---|---|---|
| `feature/engine` `1d29b14` | 16 | 0 | no re-verify route, no read routes |
| `v2/backend-integration` `a12c9c7` | 12 | 0 | no deployment routes, no read routes |

The two branches have not been checked merged. No real mainframe was used.
