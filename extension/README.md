# VeriShift Connect

Use VeriShift's COBOL-to-Python modernization from inside VS Code.

## What you need

- A running VeriShift backend (default `http://localhost:8000`).
- For translation and verification: a backend with a Gemini key and Docker.
  Without them you can still save, view, compare and reject runs.

## Using it

1. Open the **VeriShift** view in the Activity Bar.
2. Right-click a `.cbl`, `.cob` or `.cobol` file and choose
   **Modernize with VeriShift**. Choose a test suite: a JSON list such as
   `[{"id": "T-1", "stdin": "World\n"}]`.
3. Expand a run to see its progress, sources and results.
4. Right-click a run to compare, view evidence, accept, edit, reject or open
   it in Studio. Re-running verification is not available yet.
5. The **VeriShift Mainframe** side bar has **Data Sets**, **USS** and **Jobs**.
   Clicking a member opens it and keeps a copy in the "Mainframe preview"
   project. A job expands to its output files. USS, jobs and
   deployment need a backend with the Zowe adapter's deployment routes.
6. Right-click an accepted run and choose **Deploy to USS...**. You confirm
   twice: to plan, then to upload. **Deployment History...** checks the file
   again or runs a test case. The backend chooses the folder name.
7. With a v2 backend, right-click a project to import dataset members from a
   mainframe. The backend holds the mainframe credentials.

After **Edit Python**, change the copy and click the upload button at the top
right of the editor. The old results are cleared and the new version has to be
verified again.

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
