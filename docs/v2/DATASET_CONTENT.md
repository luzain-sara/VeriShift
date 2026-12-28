# Dataset content retrieval (read only)

Status: agreed between Members 2 and 3 (`extension/docs/SEQUENTIAL_DATA_CONTRACT.md` on
`feature/connect-jobs` defers to this file). Member 3 reports live Z Xplore byte integrity with backend
`dca4fe6`: `ZXP.PUBLIC.MASTER.LEDGER` (560 bytes) and `ZXP.PUBLIC.INPUT(FNAMES)` (4000 bytes), FB 80, hashes and
record framing matching after import. That is Member 3's evidence from their environment; the tests in this
repository use stand-ins only. All additions are additive. Nothing is written to the mainframe.

## Listing

`GET /api/mainframe/datasets` keeps `datasets` (names) and `truncated`, and adds `details`:

```json
{"datasets": ["IBMUSER.DEMO.TRANS"], "truncated": false,
 "details": [{"name": "IBMUSER.DEMO.TRANS", "dsorg": "PS", "recfm": "FB", "lrecl": 80,
              "organization": "sequential"}]}
```

`organization`: `partitioned` (PO, PO-E), `sequential` (PS), `unsupported` (any other dsorg), `unknown`
(z/OSMF gave none, for example a migrated dataset). `dsorg`, `recfm`, `lrecl` are `null` when unavailable.

## Content

```
GET /api/mainframe/datasets/{dataset}/content?mode=record&encoding=IBM-037
GET /api/mainframe/datasets/{dataset}/members/{member}/content?mode=record
```

The older `GET .../members/{member}` (text only) is unchanged.

| `mode` | What you get |
|---|---|
| `record` (default) | Exact record bytes, no conversion, with `record_lengths` |
| `binary` | Exact bytes, no conversion, no record boundaries |
| `text` | z/OSMF conversion to UTF-8, a newline between records. **Not lossless**: IBM documents that trailing blanks of fixed-length records are removed |

`encoding` (`IBM-` plus 2 to 5 digits) is optional. In `text` mode it selects the source code page. In the other
modes it converts nothing; it is only recorded as what you declare the data to be.

```json
{"dataset": "IBMUSER.DEMO.TRANS", "member": null,
 "dsorg": "PS", "recfm": "FB", "lrecl": 8,
 "mode": "record", "content_encoding": "base64", "content": "w8HCQEBAQEDw8fJAQEBAQA==",
 "byte_length": 16, "sha256": "<of the decoded bytes>",
 "record_lengths": [8, 8], "framed_sha256": "<of each record prefixed by its 4-byte big-endian length>",
 "source_encoding": "IBM-037", "encoding_provenance": "declared",
 "lossless": true, "source": "zosmf://host:443"}
```

- Decoding: `bytes = base64decode(content)`. Record *i* is the next `record_lengths[i]` bytes. Never add
  newlines or trim blanks. Lengths are what z/OSMF sent; they are not padded or checked against `lrecl`.
- `record_lengths` and `framed_sha256` are `null` outside `record` mode. A record descriptor word is not part
  of the record data in `record` mode.
- `text` mode: `content_encoding` is `utf-8`, `content` is the string, `byte_length` and `sha256` are of its
  UTF-8 bytes. `lossless` is `false`.
- `source_encoding` / `encoding_provenance`: `declared` (you passed `encoding`), `assumed` (text mode without
  it: IBM-1047, the documented z/OSMF default), `unknown` (`null`; record or binary without it).
- Limit: 500,000 bytes of data (1,000,000 including record framing). Larger is an error, never cut off.

## Errors (`{"detail": {"code": ...}}`)

| Status | Code | Meaning |
|---|---|---|
| 403 | `dataset_not_allowed` | not on the server allowlist |
| 404 | `mainframe_not_found` | no such dataset or member, or no permission |
| 422 | `invalid_dataset`, `invalid_member`, `invalid_request` | bad name, mode or encoding |
| 422 | `unsupported_dataset_organization` | not PS for `.../content`, not PO/PO-E for members, or unknown |
| 422 | `unsupported_record_format` | `record` or `text` with RECFM U or unknown; use `binary` |
| 422 | `not_text` | `text` mode on content that is not text |
| 502 | `mainframe_auth_failed`, `mainframe_tls_failed`, `mainframe_unreachable`, `mainframe_error`, `mainframe_response_too_large` | |
| 503 / 504 | `mainframe_not_configured` / `mainframe_timeout` | |

Retrieval sends `X-IBM-Migrated-Recall: error` in direct z/OSMF mode, so reading never recalls a migrated
dataset. A dataset without a reported dsorg is refused before any content request.

## Importing data

`POST /api/projects/{project_id}/import-zosmf` accepts `kind: "data"` sources:

```json
{"sources": [
  {"dataset": "IBMUSER.DEMO.CBL"},
  {"dataset": "IBMUSER.DEMO.TRANS", "kind": "data", "encoding": "IBM-037"},
  {"dataset": "IBMUSER.DEMO.PARMS", "members": ["RATES"], "kind": "data", "mode": "binary"}
]}
```

`mode` is `record` (default) or `binary`; text mode cannot be imported. A sequential dataset takes no
`members`; a partitioned one takes the named members, or all of them. The response gains:

```json
{"snapshot": null, "created": true, "files": [],
 "data_artifacts": [{"id": 1, "path": "data/IBMUSER.DEMO.TRANS.bin", "dataset": "IBMUSER.DEMO.TRANS",
   "member": null, "dsorg": "PS", "recfm": "FB", "lrecl": 80, "mode": "record", "byte_length": 160,
   "sha256": "...", "framed_sha256": "...", "source_encoding": "IBM-037", "encoding_provenance": "declared",
   "source": "zosmf://host:443", "created_at": "...", "execution_supported": false,
   "execution_note": "preserved as bytes; the workflow runner reads UTF-8 text only and does not use this artifact"}]}
```

`snapshot` is `null` only when every source is data. `created` is `true` if a snapshot or any artifact is new.
The import is all or nothing.

Artifacts cannot be changed or deleted. Access follows the rest of the API: the `VERISHIFT_API_TOKEN` when one
is set, otherwise this machine only. There are no per-user accounts, so a project id separates data but is not
an ownership check.

- `GET /api/projects/{project_id}/data-artifacts` lists the artifacts (the objects above).
- `GET /api/projects/{project_id}/data-artifacts/{artifact_id}` adds `content` (base64),
  `content_encoding: "base64"` and `record_lengths`. Errors: 404 `project_not_found`, `artifact_not_found`.

## Execution limits

Retrieval is not execution. Imported data artifacts are **not** bound to any workflow dataset. Binary, packed
decimal, EBCDIC and variable-length data cannot be run by the current text-based runner, and nothing is
converted. To run a workflow, supply a UTF-8 input as before (a `data/*.txt` or `.dat` file, or run inputs).

## Accepted deployment limits

- **Database:** one SQLite file (`VERISHIFT_DB_PATH`) used by one backend process. No Supabase or server database.
- **Authentication:** one shared `VERISHIFT_API_TOKEN`, or this machine only without it. No user accounts, roles
  or per-project ownership.
- **Binary execution:** none, as above.
- **TLS trust for Z Xplore:** the server identity is not independently confirmed and its certificate has no SAN
  ([ZXPLORE.md](ZXPLORE.md)).
