# Phase 2 validation record and Phase 3 design

## Live multi-file validation (merge commit `5af62ab`, 2026-12-28)

Project: the `BILL` / `PENALTY` / `WSDAYS.cpy` fixture from `backend/tests/test_multifile_docker.py`
(one local `CALL`, one shared copybook). Real Docker, temporary database, default budgets. Run numbers are
local to that database.

| Run | Candidate | Outcome |
|---|---|---|
| 1 | Gemini `gemini-3.1-flash-lite` | Translation stopped on HTTP 503. No candidate. |
| 2 | Gemini `gemini-3.1-flash-lite` | Translated, **all 5 cases crashed**. COBOL ran all 5. Not approvable (409). Mutation not run. |
| 3 | Hand-written fixture, no model (not AI output) | 5/5 matched, 3/3 mutants killed, no rule IDs on mutants. |

Run 2 defect: `print(f'{fee[0]:03d}')` with a `Decimal` raises `ValueError`. The candidate was not edited.
Its rule anchors and the file references (`src/PENALTY.cbl` lines 8-12) are correct.

Evidence: `evidence/phase2-linked-live.export.json` (run 2), `evidence/phase2-linked-control.export.json`
(run 3), `evidence/phase2-linked-refusals.json` (missing program, missing copybook, dynamic `CALL`; all 422).

## Phase 3 design (not implemented)

### 1. One logical repair per candidate version
Do this first: run 2 is a ready repair case.
- `pipeline/contracts.py`: `max_repairs` 2 to 1.
- `repair.py::_reserve_attempt`: keep counting by `base_sha256`, so restoring an old version grants nothing new.
  An attempt is used once the model has answered (proposed, stale, refused as invalid) or the user cancelled.
- A row that failed with `error_code = 'transient'` is not counted, but at most 3 such rows are allowed per
  candidate. Transport retries inside one request stay under the existing gateway and token budgets.
- Tests: `tests/test_v2_governance.py`, `tests/test_v2_contract.py`.

### 2. Append-only evidence history
Today `routers/runs.py::_invalidate` clears the reports.
- `db.py`: table `evidence_history(run_id, evidence_generation, candidate_version, candidate_sha256,
  suite_sha256, status, evidence, evidence_seal, recorded_at)`, unique on (run_id, evidence_generation), with
  triggers that refuse update and delete, like the snapshot triggers.
- Insert in `routers/runs.py::apply_update`, where the generation is advanced and the seal is written. For
  older runs, `_set` copies an unrecorded report before clearing it.
- `GET /api/runs/{id}/evidence-history`, read only. Approval never reads this table.

### 3. Rule mappings after edits and repairs
`pipeline/orchestration.py::_rules` clears `python_lines` when the candidate hash changes.
- Keep each rule's quoted first and last Python lines from translation (dropped today by
  `intelligence.py::_plain_rule`).
- For a new candidate, relocate by exact, unique quote match, per module for bundles. A missing or ambiguous
  quote stays unmapped with an uncertainty; nothing is guessed.
- Run `semantics.py::refine_mappings` per module instead of skipping bundles.
- Externally supplied Python has no quotes: it stays unmapped unless a reviewer supplies the mapping.
- Tests: `tests/test_multifile_translation.py`, `tests/test_mutation_partial.py`.

### 4. Targeted tests without a model
`orchestration.py` skips `strengthen` and `strengthen_lines` in `verify` mode, and the worker picks that mode
whenever no model is configured.
- Separate the two cases: the first verification of supplied Python may add tests; an explicit
  `/reverify` keeps running the stored tests only, so approvals are not retired by a changed suite.
- With `gemini=None`, `gaps.py` and `line_gaps.py` use only their deterministic inputs and record the rest as
  remaining gaps. A new case is accepted only after COBOL and the candidate both run and agree.
- The loan protocol's boundary generator also needs item 3.

### 5. Smaller items
- Static validation accepted run 2's candidate. Consider one instruction about formatting `Decimal` values in
  `multifile.py::instructions`; do not add output rewriting.
- The startup log says "verification pipeline disabled" without a model although re-verification still works.
- `test_docker_integration.py::test_required_output_file` failed once on Docker Desktop with
  `cp: cannot stat '/in/.'` and passed three reruns. Watch for it.
