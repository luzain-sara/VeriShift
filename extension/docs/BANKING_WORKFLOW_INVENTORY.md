# Banking workflow inventory

Member 3 to Member 1, 28 December 2026.

## Answer

**From the mainframe: nothing yet.** No COBOL, JCL, copybook or dataset has been
retrieved from a mainframe. The machine checked has no Zowe CLI, no Zowe
profile, no Zowe VS Code extension and no z/OSMF settings.

**From sample files in our repository: one workflow is ready to demonstrate,**
`bank-batch`. It is a sample written for this project, not mainframe code.

## External sources

**No complete external banking application has been confirmed.**

- **IBM Z Xplore: blocked.** The Zowe CLI is not installed or signed in here, so
  nothing was read from it.
- **Public COBOL Programming Course:** separate exercises, not an interconnected
  application. `CBL0010` does not run through VeriShift unchanged.

Details: `IBM_ZXPLORE_BANKING_DISCOVERY.md`. The demo stays on `bank-batch`.

## Mainframe discovery

| Category | Classification | Datasets and members |
|---|---|---|
| Loan servicing | Not accessible | none retrieved |
| Transaction processing | Not accessible | none retrieved |
| Account maintenance | Not accessible | none retrieved |
| Fee calculation | Not accessible | none retrieved |
| Financial reconciliation | Not accessible | none retrieved |

"Not accessible" means we could not look. It does not mean the mainframe has no
such code. Dataset names below come from the sample JCL; none is known to exist
on a real system.

## Repository samples

### 1. `bank-batch`: Engine verified (recommended for the demo)

Folder: `extension/samples/bank-batch`. Copybooks: `ACCTREC`, `RATES`.

| Order | Job / step | Program | Reads | Writes | Operation |
|---|---|---|---|---|---|
| 1 | `DLYEXTR` / `EXTRACT` | `ACCTEXT` | `DEMO.BANK.CUSTOMER` | `DEMO.BANK.ACTIVE` | Keep active accounts |
| 2 | `DLYINT` / `INTEREST` | `ACCTINT` | `DEMO.BANK.ACTIVE` | `DEMO.BANK.POSTED` | Calculate and post interest |
| 3 | `DLYRPT` / `REPORT` | `ACCTRPT` | `DEMO.BANK.POSTED` | job output | Balance report with total |

- **Engine evidence** (`feature/workflow-infrastructure` `0ca6ce5`,
  `docs/v2/evidence/WORKFLOW_EVIDENCE.md`): Gemini translated all three
  programs. COBOL and Python matched in 4 of 4 scenarios. Targeted mutants:
  15 killed, 7 survived.
- **Checked through Connect:** COBOL run, then Preview of the recorded Gemini
  Python (submitted again, no new model call). Outputs matched; total 40787.50.
- **Known open defect:** for an active record shorter than 13 characters, COBOL
  keeps it and the Python drops it. The input is malformed; the team has to
  decide what to do.

### 2. `banking`: not yet verified

Folder: `samples/workflow/banking`.

| Order | Job / step | Program | Reads | Writes | Operation |
|---|---|---|---|---|---|
| 1 | `POSTJOB` / `POST` | `POSTTXN` | `BANK.DAILY.TXN` | `BANK.DAILY.BAL`, `BANK.DAILY.REJ` | Post deposits and withdrawals |
| 1 | `POSTJOB` / `REJ` | `REJLIST` | `BANK.DAILY.REJ` | job output | List rejects, only if `POST` returns 4 or more |
| 2 | `INTJOB` / `INT` | `INTCALC` | `BANK.DAILY.BAL` | `BANK.DAILY.INT` | Calculate interest |
| 3 | `RPTJOB` / `RPT` | `DAYRPT` | `BANK.DAILY.INT` | `BANK.DAILY.RPT` | Daily report |

- **Checked through Connect:** COBOL in all three scenarios, and Preview with
  **hand-written** test Python, which matched.
- **Missing:** a Gemini translation. No recorded one was found.

### 3. Other samples: not a job chain

| Sample | What it is | Status |
|---|---|---|
| `extension/samples/conditional-batch` (`TXNVAL`, `TXNTOT`) | Validate, then total transactions | COBOL checked through Connect; no Gemini translation found |
| `samples/banking/ACCTPOST.cbl` | Single program that includes a fee | No JCL; not verified as a workflow |
| `samples/banking/INTPOST.cbl` | Single program | No JCL; not checked |
| `samples/loan_processing.cob` | Single loan program | No JCL; not checked |

We have no sample for account maintenance, and none for reconciliation
(`bank-batch` only totals balances).

## Recommendation

Demonstrate `bank-batch`: active-account extraction, interest posting and a
balance report. Call them sample programs run in GnuCOBOL and Python sandboxes,
not mainframe jobs. Leave loan servicing, account maintenance, fee calculation
and reconciliation out.

## To complete mainframe discovery

Someone with access needs to provide:

1. A z/OS system with z/OSMF: address and port.
2. A user ID with read access.
3. The dataset libraries we are allowed to read (source, JCL, copybooks, procedures).

Connect reads the mainframe through the backend, so set
`VERISHIFT_ZOSMF_URL`, `VERISHIFT_ZOSMF_USER`, `VERISHIFT_ZOSMF_PASSWORD` and
`VERISHIFT_ZOSMF_ALLOWED_DATASETS` in the backend's environment. Do not share
the password in chat or commit it. Discovery is read-only; no job needs to be
submitted.
