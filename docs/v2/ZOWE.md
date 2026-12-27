# Zowe SDK adapter

VeriShift reaches a mainframe in one of two separate ways. Both serve the same read-only dataset routes
(`/api/mainframe/*`, `POST /api/projects/{id}/import-zosmf`):

| `VERISHIFT_MAINFRAME_PROVIDER` | Path | Credentials live in |
|---|---|---|
| `zosmf` (default) | backend → z/OSMF REST | backend environment (`API_V2.md`) |
| `zowe` | backend → local adapter → official Zowe Node SDK → z/OSMF | the adapter only |

Only the Zowe way can deploy to USS and submit jobs, and only when configured: see
[MAINFRAME_ROUNDTRIP.md](MAINFRAME_ROUNDTRIP.md).

**Status: tested with the real SDK against a local stand-in z/OSMF. It has never contacted a mainframe.**
VeriShift Connect's mainframe screens are not implemented by this.

## Requirements

Node.js 22.11 or newer with npm (developed on Node 24.17.0, npm 11.13.0). Pinned in `zowe-adapter/package-lock.json`:
`@zowe/imperative`, `@zowe/core-for-zowe-sdk`, `@zowe/zos-files-for-zowe-sdk`, `@zowe/zosmf-for-zowe-sdk` 8.46.0
and `@zowe/secrets-for-zowe-sdk` 8.44.3. Zowe CLI is not required.

```
cd zowe-adapter
npm ci --ignore-scripts
npm test
```

## Start and stop

The adapter is started by a person, never by the backend. It listens on `127.0.0.1` only. Stop it with Ctrl+C.

| Adapter environment | Meaning |
|---|---|
| `ZOWE_ADAPTER_TOKEN` | required, 16+ random characters; the backend must present it |
| `ZOWE_ADAPTER_ALLOWED_DATASETS` | required, comma-separated: `HLQ.APP.**,HLQ.COPY` |
| `ZOWE_ADAPTER_PROFILE` | name of a `zosmf` profile (see below), or instead: |
| `ZOWE_ADAPTER_HOST`, `_PORT` (443), `_USER`, `_PASSWORD` | values injected at start |
| `ZOWE_ADAPTER_ENCODING` | optional mainframe code page, for example `IBM-1047` |
| `ZOWE_ADAPTER_TIMEOUT_SECONDS` | 1–120, default 20, per z/OSMF request |
| `ZOWE_ADAPTER_LISTEN_PORT` | default 8765 |
| `NODE_EXTRA_CA_CERTS` | PEM file of a private certificate authority |

```
node server.js          # in zowe-adapter/
```

Backend: `VERISHIFT_MAINFRAME_PROVIDER=zowe`, `VERISHIFT_ZOWE_ADAPTER_TOKEN` (same value),
`VERISHIFT_ZOSMF_ALLOWED_DATASETS` (JSON list, as for the direct connector) and, if the port differs,
`VERISHIFT_ZOWE_ADAPTER_URL`. A dataset must be on both allowlists. List the same patterns in both: dataset
discovery sends the backend's patterns, and the adapter refuses one it does not have.

## Profiles and credentials

- A profile is read from the global team configuration (`ZOWE_CLI_HOME`, default `~/.zowe`) of the OS user who
  starts the adapter, with its schema file. A `zowe.config.json` in the working folder is ignored. Secure values come
  from that user's credential store; another user's cannot be read.
- Profiles with `rejectUnauthorized: false` or a non-https protocol are refused. The adapter refuses to start with
  `NODE_TLS_REJECT_UNAUTHORIZED=0`.
- Never put a password or token in a committed file. Requests cannot choose a profile, host or file path.

## Using it

`POST /api/mainframe/test`, `GET /api/mainframe/datasets`, `GET /api/mainframe/datasets/{dataset}/members`, then:

```json
POST /api/projects/1/import-zosmf
{"sources": [{"dataset": "HLQ.APP.CBL", "members": ["MAIN"], "kind": "program"},
             {"dataset": "HLQ.APP.CPY", "kind": "copybook"}]}
```

Members are stored as `<DATASET>/<MEMBER>.cbl` or `.cpy` in an immutable snapshot, with origin
`zowe://<mainframe host:port>`. The import is all or nothing. Importing identical content again returns the same
snapshot (200) and records one more origin entry.

## Limits

- At most 500 datasets or members per listing; `truncated: true` says there may be more. There is no paging.
- A member is at most 500,000 bytes. Bytes arrive as z/OSMF sent them; the backend reads UTF-8, else ISO8859-1.
  A character the server's code page conversion cannot represent is replaced by z/OSMF, undetectably: set
  `ZOWE_ADAPTER_ENCODING` to the dataset's code page.
- z/OSMF sends text records as lines; trailing blanks and sequence columns are kept as sent.
- Authentication: basic, or a token stored in a profile (only basic is tested). Certificate profiles are not supported.
- The SDK follows `HTTP_PROXY`/`HTTPS_PROXY` of the adapter's environment.

## Troubleshooting

| Error code from the backend | Check |
|---|---|
| `mainframe_unreachable` "the Zowe adapter is not reachable" | the adapter is running, port matches |
| `mainframe_unreachable` | host, port, VPN, firewall |
| `mainframe_not_configured` | token, profile name, stored credentials, both allowlists |
| `mainframe_auth_failed` | user, password or token; password expiry |
| `mainframe_not_found` | the name, or the user's permission for it |
| `mainframe_tls_failed` | `NODE_EXTRA_CA_CERTS`; the certificate's host name |
| `mainframe_timeout` | network, `ZOWE_ADAPTER_TIMEOUT_SECONDS` |

The adapter prints only the operation, the status and an error code. SDK logging is turned off, because it prints
server responses.

## Proposed API additions (not implemented; needs agreement, changes `contract.py` and `openapi.json`)

| Existing | Additive change | Example |
|---|---|---|
| `GET /api/mainframe/status` → `{configured, host, allowed_datasets, problem}` | `provider` | `"provider": "zowe"` |
| `GET /api/mainframe/datasets` → `{datasets, truncated}` | `details`, which the adapter already returns | `"details": [{"dsname": "HLQ.APP.CBL", "dsorg": "PO", "recfm": "FB", "lrecl": "80"}]` |
| error codes | `mainframe_adapter_unavailable` (502), `mainframe_forbidden` (403) | `{"detail": {"code": "mainframe_forbidden", "message": "..."}}` |

Authentication is unchanged. Files: `backend/app/contract.py`, `docs/openapi.json`,
`backend/app/routers/mainframe.py`. Studio and Connect need no change today: `host` is the adapter's address
for this provider until `provider` exists, and both new fields would be optional for them.

## Still to verify on an authorized mainframe

Sign-in with a real profile and credential store; a private certificate authority; dataset patterns, member lists
and empty libraries; code page conversion of real COBOL and copybooks; 401/403/404 as your z/OSMF sends them.
