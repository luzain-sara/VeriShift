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

The integrated release candidate is undergoing final release QA. See [release validation](docs/RELEASE_QA.md) for reproduced results and remaining blockers.

## Projects and repair (v2, in integration)

The backend can import a COBOL file set (upload, a public GitHub repository, or z/OSMF datasets, untested against a real mainframe) as an immutable snapshot, expand supported copybooks, parse business
rules from the COBOL (a documented subset), trace them to files, and propose bounded repairs that a person applies. It is not yet validated against real Docker or live
Gemini. See [docs/v2/API_V2.md](docs/v2/API_V2.md) and [docs/v2/HANDOFF.md](docs/v2/HANDOFF.md).

## Running it locally

You need Python 3.11, Node.js 20.19+ or 22.12+ (including supported newer releases), npm, and Docker (Docker Desktop on Windows). Run every command from the
repository root unless a step says otherwise.

The backend does **not** read a `.env` file. Set `GEMINI_MODEL` and `GEMINI_API_KEY` in the environment of the process
that starts the backend. Without them the API and the sandbox still work, but no run is translated or verified: runs
stay "Not started" and the backend log says the pipeline is disabled.

### Windows (PowerShell)

Once installed, put `GEMINI_API_KEY` and `GEMINI_MODEL` in a `.env` file at the repository root and start both
servers with `powershell -ExecutionPolicy Bypass -File tools\start.ps1`. When the main model is overloaded or too
slow, the one retry goes to `gemini-3.1-flash-lite`, however the backend was started. A `GEMINI_FALLBACK_MODEL` line in `.env` chooses
another model; an empty value turns the fallback off.

```powershell
# 1. Sandbox images (Docker Desktop must be running).
docker build -t verishift-cobol:latest sandbox/cobol
docker build -t verishift-python:latest sandbox/python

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
# 0. setfacl: the sandbox gives its container user (UID 10001) write access to the COBOL build folder.
#    Without it batch COBOL runs report infra_error.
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
| `VERISHIFT_REQUEST_SECONDS` | 60 | 60 | Timeout per Gemini try, at most 60 |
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
python -m pytest -q backend/tests evaluation/test_independent_docker_evaluation.py --basetemp=.integration/pytest-release-UNIQUE --junitxml=.integration/backend-release.xml
# Replace UNIQUE with a fresh identifier. Docker must be reachable and both images built.
# Check the real-Docker JUnit cases: skips do not constitute Docker validation.
cd frontend && npm test && npm run typecheck && npm run build && npm audit
```

## Known limits

- **No authentication.** Anyone who can reach the API can create runs, PATCH results and record reviews. Run it only
  on a trusted machine or network.
- **Sandbox disk.** A program writes only to size-limited memory inside its container (`work_dir_bytes`, 32 MB, and
  `/tmp`, 64 MB). A result is marked truncated if the work folder is full when the program ends; a program that fills
  it and then deletes files is not detected.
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

## Release and demonstration evidence

See [Phase 13 release QA](docs/RELEASE_QA.md) for contribution pins, reproduced test
results, isolated review workflow checks, limitations and release commands. The
[demo script](docs/DEMO_SCRIPT.md) contains a read-only production evidence route.

Keep three experiments separate: the historical retained-candidate strengthening replay
(10 to 14 cases; mutation score 0/6 to 4/6), production run 4 (10/10 executed matches,
2/6 mutants killed, zero generated tests), and the independent six-defect benchmark.
The historical and production figures do not establish independent benchmark accuracy.
No new Gemini request is needed to inspect existing runs. Passing tested inputs does
not prove complete behavioural equivalence.

The reproduced independent benchmark detected 2/6 frozen seeded defects with the original
10 tests and 4/6 with the strengthened 14 (+33.33 percentage points), with zero execution
errors. Its declared RESULT-record scoring policy is separate from the historical exact
transcript experiment. See [benchmark evidence and reproduction](evaluation/final/README.md).
Rounding and negative-balance validation defects remain undetected by those frozen suites.
