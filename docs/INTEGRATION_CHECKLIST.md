# VeriShift Integration Checklist

The infrastructure is **frozen** as of 2026-12-12. Details: [TEAM_HANDOFF.md](TEAM_HANDOFF.md) · [API_INTEGRATION.md](API_INTEGRATION.md) · [EXECUTION_SECURITY.md](EXECUTION_SECURITY.md)

## Before anything else (anyone with Docker)
- [ ] `sh sandbox/build.sh` builds `verishift-cobol` and `verishift-python`.
- [ ] `cd backend && .venv/Scripts/python -m pytest -q -rs -m real_docker` gives **9 passed**. Share the output. Until then, the sandbox is unvalidated.
- [ ] `GET /api/health` shows `"docker": {"available": true}`.

## Luzain: intelligence pipeline
- [ ] Code lives in your own package (suggested `backend/app/pipeline/`); no edits to the executor or routers.
- [ ] All execution goes through `app.executor.sandbox.run_cases` / `run_batch` (or `POST /api/execute`). There is no `subprocess`, `exec` or `eval` of generated code
      (`test_only_the_sandbox_module_can_start_processes` enforces this for `backend/app`).
- [ ] Each mutant runs in its own `run_batch` or `run_cases` call; mutant source is never written to `python_source`.
- [ ] `register_reverify(fn)` is called once at startup. Agree with Rachana where it's imported.
- [ ] The run lifecycle uses `PATCH /api/runs/{id}`: `running`, then `progress` updates, then `completed` or `failed`.
- [ ] Reports include `"schema_version": "1"` and pass validation (422 otherwise):
  - [ ] `candidate_sha256 == sha256(python_source.encode("utf-8"))` of the exact stored source (LF).
  - [ ] `execution_mode` is copied from the `ExecResult`s, never hard-coded.
  - [ ] No `match` for truncated, timeout, compile_error or infra_error cases, or when the two statuses differ.
  - [ ] `score = killed / (total - invalid)` or null; `final_decision` is null.
  - [ ] Generated tests are `accepted` only if COBOL ran `ok`.
- [ ] `GEMINI_API_KEY` is read only in backend code and never placed in source, inputs or files sent to the sandbox.
- [ ] Your tests use a fake runner (`monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", fake)`) and say so; real runs are reported separately.

## Vaishnavi: legacy module and evaluation
- [ ] A single-file COBOL program (no copybooks), with its format stated (fixed or free); no extra compiler flags needed, or tell Rachana.
- [ ] `datasets/IO_SPEC.md` covers: stdin vs files, exact `ASSIGN TO` names, LINE SEQUENTIAL, ASCII, record layouts, output formatting, return codes, non-determinism.
- [ ] `datasets/initial.json` and `datasets/heldout.json` are arrays of `TestCase`:
      `{"id","stdin","files","output_files","origin","rule_ids","description"}`. IDs are unique; files have plain names; `\n` newlines;
      at most 16 output files, ≤ 1 MB each and ≤ 4 MB in total per case; each case runs in under 10 s.
- [ ] `datasets/rules.json`: `[{"id","description","cobol_lines":[start,end]}]`, with IDs matching the tests' `rule_ids`.
- [ ] `datasets/reference.py`, `datasets/defects/D*.py` and `manifest.json`: the same input and output as the COBOL, executed only through the sandbox.
- [ ] Expected outputs, if any, go in a separate `datasets/expected.json`; the COBOL execution remains the reference.

## Rachana: remaining infrastructure items (frozen; only on request)
- [ ] Wire `import app.pipeline` into `app/main.py` once Luzain's package exists.
- [ ] Implement the `/work` tmpfs plus tar-stream design if the team decides the disk-exhaustion risk must be closed before the demo.
- [ ] Re-run the browser checks after integration with real Docker and the real pipeline.
