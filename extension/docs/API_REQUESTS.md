# Backend routes VeriShift Connect needs

**Status: implemented** (`5161dad`) with the shapes below, and checked by
`dev/live-check.js` on 2026-12-28. Kept as the record of what Connect uses.

Both only read.

## 1. Read one dataset member

`GET /api/mainframe/datasets/{dataset}/members/{member}`

```json
{ "dataset": "HLQ.APP.CBL", "member": "MAIN", "content": "       IDENTIFICATION DIVISION.\n" }
```

- Same dataset allowlist, size limit and decoding as `import-zosmf`.
- Nothing is stored: no project, snapshot or file on the backend.

Without it, opening a member means importing it into a project.

## 2. Read one USS file

`GET /api/mainframe/uss/file?path=/u/veri/d1/candidate.py`

```json
{ "path": "/u/veri/d1/candidate.py", "content": "print('...')\n" }
```

- Only inside the configured USS root, like `GET /api/mainframe/uss`.
- Text only. For other bytes, answer 422 with code `not_text`.

## Errors

Use the existing shape `{"detail": {"code", "message"}}`, for example
`mainframe_not_found` (404), `path_not_allowed` (403), `too_large` (502).
A 404 **with** a code means "no such member or file"; a plain 404 tells the
extension that the route does not exist.
