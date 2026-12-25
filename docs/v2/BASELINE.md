# v2 baseline (25 December 2026)

Base: `main` at `d863b4c` (same commit as `release/verishift-final`). Work branch: `rach/m2-backend`.
`develop/v2` does not exist on the remote; the integration target is still to be agreed.

Command (Windows 11, Python 3.11.9, no Docker):

```
.venv/Scripts/python -m pytest backend/tests evaluation/test_independent_docker_evaluation.py -q
```

Before any change: **837 passed, 14 skipped, 0 failed**. Skips: 13 in `test_docker_integration.py`
("docker not found"), 1 migration test that needs a pre-existing developer database.

## Found in the repository

| Area | State before v2 |
|---|---|
| Runs, reviews, export, SQLite | present |
| Translate, compare, mutate, gap tests (loan protocol only) | present |
| Project or snapshot concept | absent |
| COBOL dependency parsing | absent (`pipeline/semantics.py` analyses the generated Python) |
| Repair | `suggest_repair()` existed; no route called it |
| Executor input | one source file, so copybooks must be expanded before execution |
| Shared contract | `app/schemas.py`, `app/reports.py` pinned by `tools/prepare_foundation.py`; left unchanged |

## Ownership

Member 2 changes are in `backend/app/` outside `executor/`, `pipeline_runtime/`, `pipeline/verification.py`
and `pipeline/adapters.py`, which were not edited. No frontend, sandbox or evaluation data was changed.
