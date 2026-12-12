# VeriShift Team Handoff (infrastructure → intelligence and evaluation)

Owner of this layer: **Rachana**, covering the FastAPI backend, SQLite, Docker sandbox, execution APIs, progress, the frontend, review and export.
This document says exactly what **Luzain** and **Vaishnavi** need to plug in. Exact HTTP shapes are in [API_INTEGRATION.md](API_INTEGRATION.md).
Security properties and their (un)verified status are in [EXECUTION_SECURITY.md](EXECUTION_SECURITY.md).

## Current status (2026-12-12)
| Area | Status |
|---|---|
| Backend API, SQLite, migrations, typed reports | implemented; **92 pass** = 45 mocked-Docker + 47 no-execution |
| Docker sandbox: isolated and batch | implemented; **never run on real Docker**, 9 real-Docker tests **skipped** |
| Frontend | implemented; **17 Vitest tests pass** (mocked API); checked manually in Chrome against the live backend (below) |
| Gemini, rule extraction, translation, verification, mutation, test generation | **not implemented here**: Luzain's scope |
| COBOL module, datasets, defect variants | **not present**: Vaishnavi's scope |

### What was checked in a real browser (Chrome, live backend and Vite, Docker absent)
| Check | Result |
|---|---|
| Upload a `.cbl` file → run created → workspace opens | works |
| Monaco: COBOL highlighting and read-only; Python highlighting and editing | works |
| Save candidate edit → "reverification has NOT started" message, evidence cleared, status `pending` | works |
| Bug found: Monaco saved **CRLF**; fixed to always store LF, then re-verified in the browser | fixed |
| Execute test case → `infra_error` + "not executed" for both languages (no false success) | works |
| Progress: the bar updated live through polling (3/10 → 7/10) and switched to completed without a reload | works; progress was **simulated** with `PATCH` |
| Verification, mutation and evidence tabs with SAMPLE evidence: MOCK badges, diff whitespace, stale warning | works; the evidence was **sample data** |
| Reject without a comment is blocked; Reject, Accept and Edit recorded or navigated | works |
| Export: attachment header, latest decision, mock notice, stale flag | works (header checked with curl; the browser download dialog was not tested) |
| `#/sample` page, no console errors | works |
| **Not tested in the browser** | real sandbox execution (no Docker); batch mode against a real backend; Firefox/Safari |

---

## For Luzain: how the intelligence pipeline plugs in

### 1. Where your code goes
Suggested location: `backend/app/pipeline/` (your package). The infrastructure imports nothing from it. You register yourself (section 3).

### 2. Execution: the only allowed way to run COBOL, Python or mutants
```python
from app.executor.sandbox import run_case, run_cases, run_batch
from app.schemas import Language, TestCase, ExecResult, ExecStatus

# ISOLATED (default, strongest): one fresh container per case
results: list[ExecResult] = run_cases(Language.cobol, cobol_src, cases, timeout=None)

# BATCH: compiles COBOL once, then executes each test case in its own isolated container
b = run_batch(Language.python, mutant_src, cases, case_timeout=None, compile_timeout=None)
b.compile.status   # "ok" | "compile_error" | "timeout" | "infra_error" | "not_applicable"
b.results          # list[ExecResult], same order as `cases`
b.execution_mode   # "docker" | "mock"
```
- These calls **block**, so call them from a background task or thread, not inside an async handler.
  Concurrency is limited process-wide to 2 containers.
- `ExecResult` fields: `test_case_id`, `status`, `exit_code`, `stdout`, `stderr`, `output_files`, `duration_ms`, `truncated`, `execution_mode`.
- **Never `exec`, `eval`, `subprocess` or `import` generated code on the host.** Not for mutants either.
- If you need HTTP instead, use `POST /api/execute` (same semantics, plus the 600 s worst-case limit).

### 3. Reverification hook
```python
from app.pipeline_hooks import register_reverify

def reverify(run_id: int) -> None:
    ...  # read the run, re-execute, write results (see 4)

register_reverify(reverify)   # e.g. at import of your package; ensure app/main.py imports it once agreed
```
- Called with `run_id` as a FastAPI **background task** after a human edits the candidate (`POST /candidate`),
  or after a `PATCH` that changes `python_source` while the run is not running.
- If no handler is registered, the API returns `"reverification": "no_pipeline_registered"` and the UI says so.
- Registration happens in `app/pipeline_runtime/`, started by `app/main.py` (see API_INTEGRATION.md, section 4).
  It connects `PipelineService` to `SqliteRunStore` (`store.py`), `SandboxExecutor` (`executor.py`) and a single worker thread (`worker.py`).

### 4. Writing results
Use `PATCH /api/runs/{id}` over HTTP, or the same fields through `app.db` in-process. The order:
```text
{"status":"running","progress":{"stage":"extracting_rules"}}
{"business_rules":[{"id":"R1","description":"...","cobol_lines":[120,135]}], "unsupported_constructs":[...]}
{"python_source":"...","progress":{"stage":"executing_cobol","completed":0,"total":40}}
... progress updates ...
{"status":"completed","verification":{...v1...},"mutation":{...v1...},"evidence":{...v1...},
 "progress":{"stage":"awaiting_review"}}
```
On failure: `{"status": "failed", "progress": {"stage": "<stage>", "message": "<reason>"}}`.

Requirements for v1 reports (enforced, otherwise 422):
- `candidate_sha256 = sha256(python_source.encode("utf-8")).hexdigest()` of the **actual** candidate that was verified.
  Hash exactly what you store, including LF line endings.
- Set `execution_mode` from the `ExecResult`s you used. Never write `"docker"` for faked runs.
- Counts must agree with the items; `score = killed / (total - invalid)`, or null.
- A case cannot be `match` if either side is truncated, timed out, failed to compile, hit `infra_error`, or the two statuses differ.
  Use the `truncated` / `*_error` verdicts.
- Normalizations only if they're listed in `policy.allowed_normalizations` (`strip_trailing_spaces`, `crlf_to_lf`) and recorded per case.
- A generated test can be `accepted` only if it ran `ok` against the COBOL reference.
- `evidence.final_decision` must be null. Approval belongs to humans.
- Mutants: report `source_sha256`, and never write mutant source into `python_source`.

Stage labels the UI displays as-is (suggested, not enforced): `queued`, `extracting_rules`, `translating`, `executing_cobol`,
`executing_python`, `comparing`, `mutation_testing`, `generating_tests`, `validating_tests`, `repairing`, `reverifying`, `awaiting_review`.

### 5. Secrets
Read `GEMINI_API_KEY` only in your backend-side code. Containers receive **no** environment variables, so never put the key in source code,
test inputs or files passed to the sandbox.

---

## For Vaishnavi: what the module and datasets must look like

### 1. COBOL program, plus a short `datasets/IO_SPEC.md`
| Item | What we need |
|---|---|
| Source format | fixed (cols 8–72) or free. The sandbox tries `cobc -x -free` first, then `cobc -x` (fixed). Say which, and whether a dialect flag (`-std=ibm`, ...) is needed; flags are **not** configurable yet |
| Structure | one main program; list copybooks or subprograms (copybooks are not supported yet: all source must be in one file) |
| Input | stdin via `ACCEPT`, and/or files. For each file: the exact name used in `SELECT ... ASSIGN TO`, the organisation (**LINE SEQUENTIAL strongly preferred**), the record layout (PIC), and the encoding (ASCII/UTF-8; **no EBCDIC**) |
| Output | `DISPLAY` and/or files (names). Exact formatting: sign style, decimal point, zero padding, trailing spaces, line endings |
| Errors | which `RETURN-CODE` / exit codes mean what |
| Determinism | no `ACCEPT FROM DATE/TIME`, random values or environment-dependent behaviour, or tell us where they are |

How the sandbox runs it:
- The working directory is `/work`, which contains your input files under their plain names. The source is read-only at `/src/program.cbl`.
- Output files must be written to the working directory with plain names, at most 16 per case, ≤ 1 MB each and ≤ 4 MB in total.
- The per-case time limit defaults to 10 s.
- There is no network and the filesystem is read-only apart from `/work` and `/tmp`.

### 2. Test datasets (exact format the API accepts)
One JSON array per file: `datasets/initial.json`, `datasets/heldout.json`. Each element is a `TestCase`:
```json
{
  "id": "TC001",
  "stdin": "0001200.00\n0.1000\n",
  "files": {"ACCOUNTS.DAT": "000100001200.00\n000200000000.00\n"},
  "output_files": ["REPORT.DAT"],
  "origin": "initial",
  "rule_ids": ["R1", "R2"],
  "description": "positive balance, 10% annual rate"
}
```
- `id` must be unique across both files.
- `origin` is `"initial"` or `"heldout"`.
- `stdin` and file contents are text, and newlines must be `\n`.
- File names must be plain names, with no folders and no `..`.
- Expected outputs are **optional**, because the COBOL execution is the reference. If you include them for your own evaluation, put them in a separate file
  (`datasets/expected.json`, mapping `{id: {"stdout": ..., "files": {...}}}`). Unknown keys inside a `TestCase` are ignored by the API.

### 3. Business-rule reference: `datasets/rules.json`
```json
[{"id": "R1", "description": "Monthly interest = balance * rate / 12, rounded half-up to cents", "cobol_lines": [120, 135]}]
```
Rule IDs must match the `rule_ids` used on test cases (and later on mutants).

### 4. Reference implementation and seeded defects
Python programs with **the same input and output** as the COBOL: the same stdin and the same file names and formats. One file each:
`datasets/reference.py`, `datasets/defects/D1.py`, ... with `datasets/defects/manifest.json`:
```json
[{"id": "D1", "rule_ids": ["R1"], "defect": "ROUND_HALF_UP replaced by truncation"}]
```
They are executed **only** through the sandbox, like any other untrusted Python.

---

## Coordination items still open
1. Where `register_reverify` is called (proposal in Luzain §3).
2. Whether the evaluation needs COBOL compile flags or copybooks. Both would need a small executor change in Rachana's scope.
3. Someone with Docker must run `sh sandbox/build.sh` and `pytest -rs tests/test_docker_integration.py` before the demo, and report the results.
4. ~~Accept on stale evidence~~: **resolved.** The server refuses `approve` with 409 when evidence is stale or the run is running, and the UI disables Accept. Not re-checked in the browser after the change; covered by API and Vitest tests.
5. The disk-exhaustion risk through `/work` is **open** (design in EXECUTION_SECURITY.md).
