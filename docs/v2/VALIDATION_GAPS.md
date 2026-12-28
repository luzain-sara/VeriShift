# What CI does not prove, and how to check it

CI (`engine-validation.yml`) runs real Docker on Ubuntu. It never calls a real model (the `gemini` job runs only on
`integration-engine-plus-v2`, and reports "NOT RUN" without a key) and never reaches a real mainframe (the Zowe
adapter talks to a local stand-in). The checks below need a machine with Docker and, for 1 and 2, a Gemini key.

Setup: Python 3.11, Node 24, Docker running, `pip install -r backend/requirements.txt -r backend/requirements-core.txt`,
`sh sandbox/build.sh`. Put `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env`; never commit or paste the key.

## 1. Modernize and verify with live Gemini (multi-file, copybooks)

    python tools/banking_validation.py --gemini --report banking-gemini-report.json

Needs `GEMINI_API_KEY` and `GEMINI_MODEL` set in the environment of this shell. Passes on exit 0 with
`RESULT: PASS`. Keep the report and `banking-generated/`. "NOT RUN" means nothing was tested.

In Studio (`tools/start.ps1`): New project, upload `samples/banking`, choose **Modernize and verify**, entry
`ACCTPOST.cbl`, test cases from `samples/banking/suites/acctpost.json`. Record the run's matched and total counts.

## 2. Live AI repair followed by a full rerun

With the backend running:

    python tools/v2_live_repair.py --base http://localhost:8000

Passes on exit 0: real evidence shows mismatches before and none after. Exit 1 is a failed result, 2 means the
check could not be carried out. This uses the single-program loan sample. CI covers the multi-file repair and
rerun in real Docker with a scripted model (`backend/tests/test_banking_repair_docker.py`).

## 3. Connect to Studio in VS Code

CI runs Connect's live check (API calls with a one-line, single-file program). It does not click in VS Code, open
Studio, or submit a multi-file project.

1. Start the backend and Studio (`tools/start.ps1`). Install Connect as in `extension/README.md`.
2. In VS Code, upload the `samples/banking` folder, then use **Modernize with VeriShift** on `ACCTPOST.cbl` (needs
   the key).
3. Use **Open in Studio**: it must open `#/runs/{id}` with the same run, 4 project files and the same counts.
4. **Edit Python**, change `amount > Decimal("500.00")` to `>=`, **Submit Edited Python**. A case must differ and
   **Accept Python...** must be refused.
5. Restore the line, submit, wait for all cases to match, then accept.

## 4. Mainframe

Not validated against z/OS. Deployment and jobs are exercised against the stand-in only.
