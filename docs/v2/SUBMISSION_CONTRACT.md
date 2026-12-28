# Submitting code to VeriShift

Studio, GitHub import and VeriShift Connect use one backend and the same three calls. There is no separate intake endpoint.

## Calls

1. `POST /api/projects` with `{"name": "..."}` returns `id`.
2. `POST /api/projects/{id}/import` with `{"files": [{"path": "MAIN.cbl", "content": "..."}, ...]}`
   returns `snapshot.id`. For a public GitHub repository use `POST /api/projects/{id}/import-git` with
   `{"repository_url", "ref", "subdirectory"}` instead.
3. `POST /api/runs`:

```json
{
  "name": "ACCTPOST",
  "project_id": 1, "snapshot_id": 1, "module_path": "ACCTPOST.cbl",
  "test_cases": [{"id": "T1", "stdin": "D|10.00\nEND\n", "origin": "manual"}],
  "python_source": "only when the user supplies Python",
  "submitted_from": "vscode"
}
```

- Nothing is compared without `test_cases`.
- One pasted program: send `cobol_source` instead of the three project fields.
- `python_source` present means the supplied Python is verified and recorded with origin `supplied`. Absent means translate.
- `submitted_from` is new and optional: `studio`, `github` or `vscode`. It is recorded as the client reports it and is **not verified**. Runs without it look as before.

## Then

| Need | Call |
|---|---|
| Open in Studio | `<studio URL>/#/runs/{run_id}` (Connect already builds this). No source or token goes in the URL |
| Start verification | `POST /api/runs/{id}/reverify` with `expected_candidate_sha256` (SHA-256 of `python_source`), optionally `test_cases`. 409 `stale_candidate`, `no_candidate`, `no_tests` or `run_not_ready`; 503 `verification_unavailable` |
| Status | `GET /api/runs/{id}/progress` |
| Results | `GET /api/runs/{id}/evidence` |

Without a translator (`health.translation.available` is false), a run with supplied Python is stored but not executed until step "Start verification".

## Limits and refusals

- Import: up to 200 files, 500,000 bytes each, 2,000,000 bytes in total; `.cbl .cob .cobol .cpy .copy`. Paths must be relative, without `..`.
- A missing or ambiguous copybook gives `422 unsupported_dependency` naming file and line, and no run is created.
- Copybooks are expanded into one source before execution, so the sandbox needs no extra files.
- GitHub import is public and read-only, and imports COBOL and copybooks only. To verify an existing Python program from the repository, load it in Studio under "Verify existing Python" (or send `python_source` to `POST /api/runs`). Importing it from GitHub is not supported: snapshots hold COBOL only, and recording which commit a candidate came from needs new storage and API fields.

## For teammates

- **Vaishnavi (Connect):** nothing is required. Optionally send `"submitted_from": "vscode"` on `POST /api/runs`.
- **Luzain (Engine):** no Engine interface changed.
