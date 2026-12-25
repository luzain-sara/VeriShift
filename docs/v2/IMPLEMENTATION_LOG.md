# Implementation and contract-change log (Member 2)

## 25 December 2026

Storage (additive, applied at startup; no column or table is dropped):
- New tables `projects`, `snapshots`, `snapshot_files` (update triggers block changes), `target_versions`,
  `rule_contracts`, `repair_proposals`.
- New columns on `runs`: `project_id`, `snapshot_id`, `module_path`, `source_map`, `candidate_version`.
- New columns on `reviews`: `candidate_sha256`, `suite_sha256`, `candidate_version`, `snapshot_id`.
- To roll back, run the previous code on the same database: it ignores the new tables and columns.
  Back up the database first if that matters.

Contract (see [API_V2.md](API_V2.md)):
- New `/api/projects` routes and `/api/runs/{id}` version, rule, proposal and repair routes.
- `POST /api/runs`: `cobol_source` may be replaced by `project_id` + `snapshot_id` + `module_path`.
- Optional `expected_candidate_sha256` on review and candidate edit.
- Approvals for a replaced candidate or suite are no longer reported as current.
- Run/Review/CandidateEdit additions live in `app/schemas_v2.py` because the shared schema is pinned.

Decisions:
- Extended mutation operators (arithmetic, boolean, rounding) are off unless
  `VERISHIFT_EXTENDED_MUTATIONS=1`, so the validated v1 mutant set does not change.
- Contracts are trusted only when submitted by a person.
- A repair that changes more than max(20, half) of the candidate's lines is refused.

Deferred: Git URL import, checkpoints/restore route (history is kept and readable), automatic contract
derivation from COBOL, Zowe connector, record-filter mutations, cancellation.

### Test results for this milestone

`python -m pytest backend/tests evaluation/test_independent_docker_evaluation.py` (Windows 11, Python 3.11.9):
**926 passed, 14 skipped, 0 failed.** Skipped: 13 real Docker tests ("docker not found") and 1 migration test
that needs a pre-existing developer database. Not run: frontend tests (no frontend change), Docker, GnuCOBOL,
live Gemini.
