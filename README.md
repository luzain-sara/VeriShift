# VeriShift

### Modernize the code. Preserve the behaviour.

**Verified AI Modernization of Legacy Code**

CODERED'26 | Niveus Solutions | Track 01 | PS 01

## Overview

VeriShift is a Gemini-powered modernization assurance platform designed to detect hidden behavioural changes during COBOL-to-Python migration.

Unlike conventional AI-based code translation tools, VeriShift challenges the adequacy of existing tests through business-rule-aware semantic mutation testing and verification-gap-driven test generation.

## The Problem

AI-generated modernized code can pass existing tests while silently altering critical business rules, financial calculations, boundary conditions and error-handling behaviour.

The real risk isn't failed translation. It's undetected behavioural change.

## Core Capabilities

- **Understand & Translate:** Gemini-assisted legacy code analysis, source-linked business-rule extraction and COBOL-to-Python translation.
- **Execute & Verify:** Isolated execution of both implementations using identical inputs and deterministic output comparison.
- **Challenge & Improve:** Semantic mutation testing, surviving mutation analysis and targeted test generation.
- **Review & Approve:** Source-linked evidence, unresolved-risk reporting and human approval.

## Technical Innovations

1. Executable business-rule contracts.
2. Business-rule-aware semantic mutation testing.
3. Verification-gap-driven test generation.
4. Evidence-driven review prioritization.

## Technology Stack

| Layer | Technologies |
|---|---|
| AI Intelligence | Google Gemini API |
| Frontend | React, TypeScript, Monaco Editor |
| Backend | Python, FastAPI, Pydantic |
| Execution | GnuCOBOL, Docker, Python |
| Verification | Python AST, Pytest |
| Evidence & Reporting | SQLite, JSON, HTML |
| Version Control | Git, GitHub |

## Team Nova

| Member | Technical Ownership |
|---|---|
| Luzain Sara Mansoor — Team Lead | AI Intelligence, Core Verification & Mutation Engine |
| Rachana Shende | Product Workspace, Backend API & Execution Infrastructure |
| Vaishnavi H | Legacy Systems, Test Engineering & Experimental Evaluation |

## Development Status

Shortlisted for Round 2 of CODERED'26.

The prototype is currently under development.

## Running it locally

You need Python 3.11, Node.js 20 or later, and Docker (Docker Desktop on Windows). Run every command from the
repository root unless a step says otherwise.

The backend does **not** read a `.env` file. Set `GEMINI_MODEL` and `GEMINI_API_KEY` in the environment of the process
that starts the backend. Without them the API and the sandbox still work, but no run is translated or verified: runs
stay "Not started" and the backend log says the pipeline is disabled.

### Windows (PowerShell)

```powershell
# 1. Sandbox images (Docker Desktop must be running). Git Bash provides sh.
sh sandbox/build.sh

# 2. Backend: FastAPI from requirements.txt, the Gemini client from requirements-core.txt
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r backend/requirements.txt -r backend/requirements-core.txt
$env:GEMINI_MODEL = "<an available Gemini model>"
$env:GEMINI_API_KEY = "<your key>"
cd backend
..\.venv\Scripts\python -m uvicorn app.main:app --port 8000

# 3. Frontend, in a second terminal
cd frontend
npm ci
npm run dev        # http://localhost:5173, forwards /api to port 8000
```

### Linux (Ubuntu)

```sh
# 0. setfacl: the sandbox gives its container user (UID 10001) write access with access lists.
#    Without it every run reports infra_error and nothing executes.
sudo apt-get install -y acl

# 1. Sandbox images (your user must be able to run docker)
sh sandbox/build.sh

# 2. Backend
python3.11 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt -r backend/requirements-core.txt
export GEMINI_MODEL="<an available Gemini model>"
export GEMINI_API_KEY="<your key>"
cd backend && ../.venv/bin/python -m uvicorn app.main:app --port 8000

# 3. Frontend, in a second terminal
cd frontend && npm ci && npm run dev
```

The work folders must be on a filesystem with access-list support (ext4 and xfs have it; the default `/tmp` does).

### Pipeline budget and Gemini settings

Set these in the backend process, like `GEMINI_MODEL`. Each verification job gets a fresh budget. Unset keeps the
default; an invalid value stops the backend at startup with a message naming the variable.

| Variable | Default | Demo | Meaning (per job unless noted) |
|---|---|---|---|
| `VERISHIFT_MAX_API_CALLS` | 8 | 10 | Gemini requests, retries included |
| `VERISHIFT_MAX_TOKENS` | 40000 | 80000 | Tokens reserved for Gemini requests |
| `VERISHIFT_MAX_EXECUTIONS` | 500 | | Sandbox executions |
| `VERISHIFT_MAX_MUTANTS` | 40 | | Mutants tested |
| `VERISHIFT_MAX_PROPOSALS` | 30 | | Proposed test inputs tried |
| `VERISHIFT_MAX_REPAIRS` | 2 | | Accepted, but the current pipeline never asks for a repair |
| `VERISHIFT_WALL_SECONDS` | 600 | | Wall time |
| `VERISHIFT_CASE_TIMEOUT` | 10 | | Seconds per test case, at most 60 |
| `VERISHIFT_ATTEMPTS` | 2 | | Tries per Gemini request, 1 to 3 |
| `VERISHIFT_REQUEST_SECONDS` | 30 | 60 | Timeout per Gemini try, at most 60 |
| `VERISHIFT_CACHE_SIZE` | 32 | | Cached Gemini replies (whole process), 0 to 128 |

**The demo values have not been tried against live Gemini.** They follow from the reservations: each translation try
reserves 16000 tokens and each test-proposal try 8000.

- At 40000, a translation leaves room for 3 proposal requests. If the translation has to be retried (32000), only 1.
- At 80000, a translation leaves room for 8 (16000 + 8 x 8000), which needs 9 requests; hence 10 API calls, not 8.
- A 60 second timeout gives a long translation more time. Two tries then take at most about 120 of the 600 seconds.

**Fixed limit:** the 16000 per translation is set inside the pipeline and cannot be configured. It covers input and
output together, and input is counted as one token per byte. About 4100 bytes are fixed prompt and schema, so the
COBOL source and the reply share the rest: a 6 KB program leaves about 5700 tokens for the reply, and above roughly
11 KB translation fails before Gemini is called.

### Tests

```sh
python -m pytest -q backend/tests      # real-Docker tests are skipped when Docker is unavailable
cd frontend && npm test && npm run typecheck && npm run build
```

## Known limits

- **No authentication.** Anyone who can reach the API can create runs, PATCH results and record reviews. Run it only
  on a trusted machine or network.
- **No sandbox disk limit.** A program can fill the backend's temporary folder during its time limit; output that is
  read back is bounded, the files written are not.
- **Cleanup outside the concurrency limit.** When the backend cannot delete files a program locked, a cleanup
  container empties the folder. It has the same restrictions as other containers but does not count against
  `max_concurrent_containers`.
- **One backend process per database.** The pipeline worker assumes it is the only writer of its runs.
- **Passing is not proof.** Matching outputs on the tested inputs do not prove the programs are equivalent; a person
  approves, and only runs whose evidence is ready for review can be approved.

## Engineering Principles

- Original COBOL serves as the behavioural reference.
- Gemini assists with reasoning and generation.
- Deterministic execution provides verification evidence.
- Passing tests do not prove complete behavioural equivalence.
- Human engineers retain final approval authority.

---

**VeriShift — Verify the code. Challenge the tests.**
