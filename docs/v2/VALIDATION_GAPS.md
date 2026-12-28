# What CI does not prove, and how to check it

CI (`engine-validation.yml`) runs real Docker on Ubuntu. It never calls a real model (the `gemini` job runs only on
`integration-engine-plus-v2`, and reports "NOT RUN" without a key) and never reaches a real mainframe (the Zowe
adapter talks to a local stand-in). The checks below need a machine with Docker and, for 1 and 2, a Gemini key.

Setup, from the repository root in Git Bash (on Windows use `.venv/Scripts/python` for `python` if the venv is not
activated):

    python -m venv .venv && . .venv/Scripts/activate      # Linux/macOS: . .venv/bin/activate
    pip install -r backend/requirements.txt -r backend/requirements-core.txt
    (cd frontend && npm ci)
    sh sandbox/build.sh                                    # Docker must be running

Create `.env` in the root with `GEMINI_API_KEY=...` and `GEMINI_MODEL=...`. Never commit or paste the key.

## 1. Modernize and verify with live Gemini (multi-file, copybooks)

    set -a; . ./.env; set +a
    python tools/banking_validation.py --gemini --report banking-gemini-report.json

Passes on exit 0 with `RESULT: PASS`. Keep the report and `banking-generated/`. "NOT RUN" means nothing was tested.

In Studio (`powershell -ExecutionPolicy Bypass -File tools\\start.ps1`): create a project, upload `samples/banking`
(4 files), choose **Modernize and verify**, entry `ACCTPOST.cbl`, test cases from
`samples/banking/suites/acctpost.json` (17 cases; verification may add generated ones). Record matched and total.

## 2. Live AI repair followed by a full rerun

With the backend from `tools/start.ps1` running, in a second shell:

    python tools/v2_live_repair.py --base http://localhost:8000

It asks for confirmation before applying. Passes on exit 0: real evidence shows mismatches before and none after.
Exit 1 is a failed result, 2 means the check could not be carried out. This uses the single-program loan sample. CI
covers the multi-file repair and rerun in real Docker with a scripted model
(`backend/tests/test_banking_repair_docker.py`).

## 3. Connect to Studio in VS Code

CI runs Connect's live check (API calls with a one-line, single-file program). It does not click in VS Code, open
Studio, or submit a multi-file project.

1. Start the backend and Studio (`tools/start.ps1`). Build and install Connect:

       cd extension && npm ci && npm run package && code --install-extension verishift-connect-0.3.1.vsix --force

   Run **Developer: Reload Window**.
2. In the **VeriShift** view, run **Upload COBOL Folder...** on `samples/banking`. Run **Modernize with VeriShift** on
   `ACCTPOST.cbl` and choose `samples/banking/suites/acctpost.json` (needs the key).
3. Right-click the run, **Open in Studio**: Studio must show the same run number, the same matched and total counts,
   and the project's 4 files.
4. **Edit Python**, change `amount > Decimal("500.00")` to `amount >= Decimal("500.00")` (or the equivalent
   threshold test if the translation is written differently), then click the upload button at the top right of the
   editor. At least one case must differ and **Accept Python...** must be refused.
5. Restore the line, upload again, wait for every case to match, then accept.

Record the run number, the counts at steps 3 to 5 and the Connect version.

## 4. Mainframe

Not validated against z/OS. Deployment and jobs are exercised against the stand-in only.
