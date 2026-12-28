# Mainframe data: gap analysis and proposed contract

**Superseded:** Member 2 implemented this in `dca4fe6`, and both agreed
`docs/v2/DATASET_CONTENT.md` (backend branch) as the contract. Connect uses
`details`, the `/content` routes and `kind: "data"`; tested with mock data only so
far. Imported data is not a workflow input. What follows is the original proposal.

**Live verification** (backend `dca4fe6`). Both datasets were checked through
Connect's compiled code, then in VS Code itself: **Import from Mainframe** stored
both as data with `snapshot: null`, and **Save to Workspace** on `MASTER.LEDGER`
wrote the same 560 bytes.

| Item | `MASTER.LEDGER` (PS) | `INPUT(FNAMES)` (PO-E) |
|---|---|---|
| RECFM, LRECL | FB 80 | FB 80 |
| Bytes, records | 560, 7 of 80 | 4000, 50 of 80 |
| SHA-256 and record framing | match | match |
| Saved file equals retrieved bytes | yes | yes |
| Stored artifact passes the same checks | yes | yes |
| Data-only import | `snapshot: null`, 2 artifacts, `execution_supported: false` | |

`MASTER.LEDGER` also equals an earlier direct z/OSMF binary read. All 42 listed
datasets had `details`; `lrecl` is a number or null, and `source_encoding` is null.

The server identity is **not independently verified**: the certificate authority
was trusted on first use. Authoritative confirmation is still wanted.

## What exists

| Capability | Backend (z/OSMF) | Zowe adapter | Connect |
|---|---|---|---|
| List allowed datasets | names only | returns `dsorg`, `recfm`, `lrecl` | tree grouped by last qualifier |
| List and read PDS members | yes, **verified live** | yes (mocks) | open read-only, import, Discover Jobs |
| Read a sequential dataset | **no, not even internally** | **no** | no |
| Binary or record-mode read | no (`X-IBM-Data-Type: text` only) | members only | no |
| Data as workflow input | snapshot holds text only | not applicable | from a local folder only |

The workflow contract already has `organization: "sequential"` (fixed-length
records). No route delivers mainframe data into it.

## Evidence from the live system

Read with a separate read-only script, as text and as binary.

| Dataset | Format | Binary bytes | Records | Text mode |
|---|---|---|---|---|
| `ZXP.PUBLIC.MASTER.LEDGER` | FB 80 | 560 | 7 | trailing blanks removed |
| `ZXP.PUBLIC.SAMPDATA` | FB 120 | 120000 | 1000 | trailing blanks removed |
| `ZXP.PUBLIC.DB2.DATA` | F 170 | 7650 | 45 | lines of 138 to 146; non-text bytes damaged |

Binary length is exactly records x record length. The dataset list gives `dsorg`,
`recfm` and `lrecl`, but **no encoding (CCSID)**.

## Proposed API (all `GET`, same allowlist and limits)

### 1. Dataset attributes

`GET /api/mainframe/datasets` keeps `datasets` and `truncated`, and adds:

```json
"items": [{ "name": "HLQ.APP.DATA", "dsorg": "PS", "recfm": "FB", "lrecl": 80 }]
```

### 2. Read data

`GET /api/mainframe/datasets/{dataset}/content`
`GET /api/mainframe/datasets/{dataset}/members/{member}/content`

```json
{
  "dataset": "HLQ.APP.DATA", "member": null,
  "dsorg": "PS", "recfm": "FB", "lrecl": 80,
  "transfer": "binary",
  "bytes": 560, "records": 7, "sha256": "<hex>",
  "content_base64": "<unconverted bytes>",
  "text": null,
  "encoding": null
}
```

- `F` and `FB`: binary; reject a length that is not a multiple of `lrecl`.
- `V` and `VB`: z/OSMF record mode (each record prefixed by its length), because
  plain binary loses the record boundaries. From IBM's documentation; not tried.
- `text` is given only if every byte converts to a printable character, one line
  per record. `encoding` then names the code page used and whether it was assumed.
- Never convert packed or binary fields.

### 3. Import as workflow input

`POST /api/projects/{id}/import-zosmf` accepts another source kind:

```json
{ "dataset": "HLQ.APP.DATA", "kind": "data", "members": null }
```

Printable data is stored as `data/<NAME>.txt`, with format metadata in the
snapshot. Binary data needs a decision from Member 2, because snapshots reject
control characters.

### Errors

As today, plus `422 not_sequential`, `422 bad_record_length` and
`413 data_too_large`. Error bodies never contain dataset content.

## Ownership

| Work | Owner |
|---|---|
| Routes, z/OSMF reads, record handling, snapshot storage, engine input | Member 2 |
| Zowe adapter equivalent | Member 2 |
| Tree, pickers, showing attributes, calling the routes | Member 3 |

**Questions for Member 2:** may binary data be stored, and how? Which code page is
the default? Are the 500 KB per file and 2 MB per import limits right for data?

## Tests

- **Member 2:** fake z/OSMF cases for FB, F, VB, a short record, non-text bytes,
  over-limit, not allowlisted, 401; and that only `GET` is sent.
- **Member 3:** mock route responses for the tree, open and import.
- **Live verification is recorded separately.** For these routes: none yet.

## Connect changes made without waiting for Member 2

| Change | State |
|---|---|
| Choose libraries and members before Discover Jobs (at most 199) | Done; tried against the live system |
| "Save to Workspace" on a member, never overwriting | Done; tried against the live system |
| A sequential or VSAM dataset shows its type and is not expanded | Done for backends that send item 1; **this one does not yet**, so expanding such a dataset still calls the member route and then explains the failure |

Needing item 2: opening a sequential dataset, and choosing data in the import.
