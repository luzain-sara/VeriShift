# Backend routes VeriShift Connect needs

For: the backend owner. Status: **proposed, not implemented** on
`feature/engine` (`1d29b14`) or `v2/backend-integration` (`a12c9c7`).

The extension already calls both routes and explains when they are missing.
Please reply if you want different names or shapes.

Both only read. The Zowe adapter on `feature/engine` already has the
operations (`zowe.member_bytes`, `zowe.uss_file`), so each needs a route.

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
