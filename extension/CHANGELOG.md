# Changelog

## 0.5.0

- Job workflows: compare Python with COBOL, repair, re-verify, accept or reject
  as the backend allows, and edit a candidate. Inputs can be declared absent (no file, not the same as an empty one), and
  missing-input blockers are explained. `scenarios.json` is uploaded so
  its inputs are required.
- Repair Python: ask the backend to repair a verification mismatch of one
  program, review the diff, then apply and re-verify or reject it. Not yet
  validated with the real Gemini model.
- Candidate Versions: see where each version came from, open, compare and
  restore.
- A workflow run that completed is reported as not compared, and quota failures
  are named.
- Choose mainframe members, save them byte for byte and import data artifacts.
- Preview finds Python made earlier from the same files.
- Python from a workflow run opens read-only, not as unsaved files.
- A short loss of connection no longer ends the watch on a run, or loses
  Python being generated beside a program.
- Two job graph tabs cannot start runs at the same time.
- Workflow runs are checked sooner, and watching stops after 15 minutes.
- Right-click a COBOL file for its evidence, comparison, verification and Studio.
- Run a discovered workflow on the backend, modernize it with the backend's
  Gemini and preview the stored Python.
- Discover JCL Jobs: job dependency graph and extraction manifest from a
  folder or the mainframe. Order is inferred from datasets, and said so.
- Opening a program that was never modernized generates its Python when the
  backend can translate (setting `verishift.autoModernize`).
- Clicking any COBOL file, or a program in Projects, opens its Python beside
  it, with a header and a Modernize button when there is none yet.
- Open COBOL and Python side by side; Modernize now sends copybooks too.
- Modernize can verify your own Python file, without an AI key.
- Runs are marked as submitted from VS Code (`submitted_from`).
- Import COBOL Program: preview, find copybooks and copy into the workspace.
- Compile and run local COBOL with GnuCOBOL (real execution on this computer).
- Open Assurance Workbench: COBOL, Python and a results panel side by side,
  with per-case results, the mutant list and an averaged assurance score.
- Suggest Targeted Tests: shows the backend's test suggestions without running them.
- Save a run's COBOL, Python, tests and evidence into the workspace.
- Deployment History section, and datasets grouped into Programs, Copybooks and JCL.
- F12 on a COPY line opens the copybook; JCL colouring; Copy Name.
- A VeriShift output log and a connection item in the status bar.

## 0.3.1

- "Verified acceptance" is shown only when the backend reports it.
- Edited Python is re-verified explicitly when that is not queued
  automatically.
- Member and USS file reading checked against the real backend routes.

## 0.3.0

- Fixed: **Accept Python** failed on the newest backend, which needs to be told
  which evidence was reviewed.
- **Re-run Verification** works where the backend supports it.
- Read a member or a USS file without storing a copy (needs the backend's
  two read routes).

## 0.2.0

- Mainframe side bar: Data Sets, USS and Jobs; open a member or a job output
  file; COBOL colouring. Connection state is shown.
- Deploy an accepted run to USS, check it, run test cases and JCL members, and
  read job output.
- The backend's environment label is shown; stand-in and mock setups are marked
  as not a real mainframe.
- Edited Python can still be submitted after a restart.
- Views reload when the backend address changes.
- Mainframe features are tested with mocks only, never against a real mainframe.

## 0.1.0

- Verification Runs view with run details.
- Modernize a COBOL file, with progress while the backend works.
- Side-by-side COBOL and Python comparison, and an evidence page.
- Accept, edit and reject, using the backend's review rules.
- Projects (v2 backend): upload a COBOL folder, check dependencies and modernize a program.
- Approval eligibility and trust come from the backend.
- Key findings and rules with source references.
- Mainframe connection test and dataset import (tested with mocks only).
- Open a run in Studio; optional access token.
