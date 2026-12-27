# VeriShift v2 API contract (additions to v1)

For client authors (Studio and Connect). Start with [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md).
`docs/openapi.json` is the schema source of truth; this page explains behaviour. Example requests and responses are in [fixtures/](fixtures/). Fixtures are
development-only; any execution result in them is a synthetic mock.

## Compatibility

- **Breaking:** `approve` must send `expected_evidence_revision` (`422` without it).
- **Breaking for strict clients:** a case verdict can be `unavailable`.
- Behaviour change: an earlier approval stops being current once the run's evidence is generated again.
- Otherwise v1 routes, requests and status codes still work. Run detail responses add `trust` and
  `source_files`; the list does not.
- Runs that belong to a project also carry `project_id`, `snapshot_id`, `module_path`, `source_map`,
  `candidate_version`.
- Review objects gain `candidate_sha256`, `suite_sha256`, `candidate_version`, `snapshot_id` (null on old rows).
- The export gains a `provenance` object, including the source-extracted rules (`provenance.extraction`).
- Behaviour change: `latest_human_decision` is null when the newest decision is an `approve` for a candidate
  or test suite that is no longer current. In v1 such an approval could stay "current" when one PATCH
  replaced the candidate and the reports together.
- Behaviour change: a body holding an unpaired surrogate, `NaN`, an infinite number or non-UTF-8 bytes is
  refused with `422 invalid_body`. Before, such a value answered 500 and could leave `GET /api/runs` failing
  for every client, or (`NaN` in free-form rules) was stored and returned as `null`.
- Access control is new: see "Access and limits". Local use through the Studio proxy needs no change.
  Browser-based clients on another origin need `VERISHIFT_CORS_ORIGINS`.

## Access and limits

| Setting | Effect |
|---|---|
| no `VERISHIFT_API_TOKEN` (default) | Only loopback peers with a loopback `Host` are answered (`403 forbidden_client`, `forbidden_host`). State-changing requests carrying a browser `Origin` must come from a local page or `VERISHIFT_CORS_ORIGINS` (`403 forbidden_origin`). `VERISHIFT_ALLOWED_HOSTS` (JSON list) adds host names. |
| `VERISHIFT_API_TOKEN` set | Every request except `/api/health`, `/docs`, `/redoc` and `/openapi.json` needs `Authorization: Bearer <token>` (`401 unauthorized`). **Studio does not send a token**, so do not set it for Studio use. |
| `VERISHIFT_MAX_BODY_BYTES` | Default 16,000,000; larger requests get `413 request_too_large` before being parsed. |

The token is a single shared secret, not user accounts: `reviewer` and `editor` names are still self-declared.
Use TLS in front of the backend if it leaves the machine.

## Projects and snapshots

1. `POST /api/projects` `{"name", "description"?}`
2. `POST /api/projects/{project_id}/import` `{"files": [{"path", "content"}]}`
3. `GET /api/projects/{project_id}/dependencies?module_path=...`
4. `POST /api/runs` `{"name", "project_id", "snapshot_id", "module_path", "test_cases"?, "python_source"?, "business_rules"?}`

Snapshots are also protected in the database: `UPDATE` and `DELETE` are refused.

Import rules: relative paths only; `.cbl .cob .cobol .cpy .copy`; UTF-8 text; at most 200 files, 500,000 bytes
per file, 2,000,000 bytes in total. All files are accepted or none. The same file set returns the existing
snapshot with `200` and `"created": false`. Snapshots cannot be changed. Server paths and uploaded archives are
not accepted.

### Import from GitHub

`POST /api/projects/{project_id}/import-git`
`{"repository_url": "https://github.com/<owner>/<repository>", "ref"?: "main", "subdirectory"?: "src"}`

`ref` is a branch, tag or full commit SHA (default `HEAD`). The response adds `source` (with the resolved
`commit_sha`), `skipped` (path and reason; at most 200 listed, `skipped_count` is the total) and `notes`.
`GET .../files` and the export list every origin of a snapshot.

- Public `github.com` repositories only. No credential is accepted or sent; a private repository gives `404`.
- The backend downloads the HTTPS zip archive from `codeload.github.com`. No `git` program runs, so no hooks,
  submodules or repository scripts are involved. Submodule contents are not fetched.
- Only COBOL sources and copybooks are kept. Other files, symbolic links, Git LFS pointers, non-UTF-8 files and
  oversize files are listed in `skipped`. EBCDIC is not converted.
- Limits: 20,000,000 byte archive, 10,000 entries, 60 s download, 2 imports at a time, then the upload limits
  above (200 files, 2,000,000 bytes). Use `subdirectory` for larger repositories.
- Errors: `422 invalid_repository`, `invalid_ref`, `invalid_import`; `404 repository_not_found`;
  `413 repository_too_large`; `429 import_busy`; `502 fetch_failed`, `invalid_archive`, `commit_mismatch`;
  `504 fetch_timeout`.
- The backend needs outbound HTTPS. A system proxy set in the environment is used.

`GET /api/projects`, `GET /api/projects/{project_id}` (snapshots and runs),
`GET /api/projects/{project_id}/files`, `GET /api/projects/{project_id}/files/content?path=...`.
`snapshot_id` is an optional query parameter on the read routes (default: newest) and required to create a run.

### Import from z/OS (optional)

A **direct, read-only z/OSMF REST integration**: the backend calls the z/OSMF data set REST interface itself.
Zowe CLI and the Zowe SDKs are not used or required, and Zowe team configuration files are not read.

**Status: tested only against fake servers. No real mainframe has been contacted.** Validation is pending
authorized access; the checklist is in [HANDOFF.md](HANDOFF.md).

Server environment. All are required except the CA file:

| Variable | Value |
|---|---|
| `VERISHIFT_ZOSMF_URL` | `https://host:port` (a gateway base path may be included) |
| `VERISHIFT_ZOSMF_USER`, `VERISHIFT_ZOSMF_PASSWORD` | a read-only account is enough |
| `VERISHIFT_ZOSMF_ALLOWED_DATASETS` | a **JSON list**, e.g. `["IBMUSER.VERISHIFT.**", "PROD.COPYLIB"]`. A plain comma-separated string stops the backend at startup |
| `VERISHIFT_ZOSMF_CA_FILE` | PEM bundle for a private certificate authority. It **replaces** the system trust store for this connection |

`GET /api/mainframe/status`, `POST /api/mainframe/test`, `GET /api/mainframe/datasets`,
`GET /api/mainframe/datasets/{dataset}/members`, and
`POST /api/projects/{project_id}/import-zosmf`
`{"sources": [{"dataset": "IBMUSER.VERISHIFT.CBL", "members"?: ["LOANMAIN"], "kind": "program" | "copybook"}]}`.

Members become `<DATASET>/<MEMBER>.cbl` or `.cpy`, with the upload limits (200 members, 500,000 bytes each).

| Behaviour | Detail |
|---|---|
| Authentication | HTTP Basic on every request, over TLS. IBM also documents certificate and token authentication; neither is implemented, and no session token is reused. A wrong password is sent once per API call; repeated failed sign-ons can lock a z/OS user ID |
| CSRF header | `X-CSRF-ZOSMF-HEADER` is sent on every request. IBM requires it on cross-site requests from browser and non-browser clients, with any value |
| TLS | certificate and host name are always verified; there is no switch to turn that off. Plain `http` is refused |
| Redirects | refused, so credentials cannot be sent to another host |
| Timeouts | 20 s per network operation, 120 s for a whole import or listing request |
| Retrieval | `X-IBM-Data-Type: text`. z/OSMF converts from EBCDIC, by default to ISO8859-1; the backend reads UTF-8 and falls back to Latin-1 |
| Listings | at most 500 names per request (`X-IBM-Max-Items`); `truncated: true` means there may be more. An import of a whole dataset whose listing was cut off is refused |
| Partial data | a body that ends before its declared length is an error. An import stores every requested member or nothing |

Everyone who can call this API uses the configured account, so keep the allowlist narrow. Errors:
`503 mainframe_not_configured`; `403 dataset_not_allowed`; `404 mainframe_not_found` (also when z/OSMF answers
403); `422 invalid_dataset`, `invalid_member`, `invalid_import`; `502 mainframe_auth_failed`,
`mainframe_tls_failed`, `mainframe_unreachable`, `mainframe_error`, `mainframe_response_too_large`;
`504 mainframe_timeout`. Upload and Git import work whether or not a mainframe is reachable.

IBM references: [z/OSMF REST services](https://www.ibm.com/docs/SSLTBW_2.4.0/com.ibm.zos.v2r4.izua700/IZUHPINFO_RESTServices.htm),
[list data sets](https://www.ibm.com/docs/en/SSLTBW_2.3.0/com.ibm.zos.v2r3.izua700/IZUHPINFO_API_GetListDataSets.htm),
[list members](https://www.ibm.com/docs/en/SSLTBW_2.3.0/com.ibm.zos.v2r3.izua700/IZUHPINFO_API_GetListDataSetMembers.htm),
[read a data set or member](https://www.ibm.com/docs/en/SSLTBW_2.3.0/com.ibm.zos.v2r3.izua700/IZUHPINFO_API_GetReadDataSet.htm).

### Supported dependencies

`COPY name.` alone on its line, matching exactly one file, nested allowed. `CALL "NAME"` with a literal name, to
a program inside the same source file or to exactly one other program file of the snapshot (see "Multi-program
applications"). A module with anything else is refused with `422 unsupported_dependency`; nothing is guessed
or truncated. Issue codes: `missing_copybook`, `ambiguous_copybook`, `unsupported_copybook`, `copy_cycle`,
`copy_depth`, `format_mismatch`, `not_a_program`, `dynamic_call`, `external_call`, `call_cycle`,
`call_case_mismatch`, `unsupported_call`, `missing_call` and
`ambiguous_call` (inventory only), `unsupported_construct`, `context_budget`, and the non-blocking
`protocol_unsupported`: the source does not use the `loan-processing-v1` prompt. It is still translated (see
"Translation protocol"); automated gap tests and the loan contract types do not apply to it.

**Translation protocol.** A source with the loan prompt is handled as before. Any other program with a
`PROCEDURE DIVISION` is translated as `stdin-stdout-v1`: one input line per `ACCEPT`, the same `DISPLAY` output.
For it there are no required output markers, no loan-specific rule remapping and no automated gap tests (a
limitation says to add cases for surviving mutants by hand), and constructs the parser does not understand are
listed in `limitations`. Behaviour is checked only on the supplied test cases. File I/O and `EXEC` remain unsupported.

A project run's `cobol_source` is the module with its copybooks expanded. `source_map` maps its line ranges
back to snapshot files.

### Multi-program applications

`module_path` is the entry point. `cobol_source` holds it first, then each statically called program once
(breadth first, in `CALL` order), each with its copybooks and closed by `END PROGRAM`. Added `END PROGRAM` lines
are in no `source_map` range. At most 20 programs, within the size limits above. Refused: dynamic `CALL`; a target
that is missing or matches several files, or is a system routine (`SYSTEM`, `CBL_*`, `C$*`); a `CALL` whose letter case differs from the
`PROGRAM-ID`; call cycles; `ENTRY` or `CANCEL` in linked programs; a linked file holding several programs; and
mixed source formats.

Rules of a source with several programs are read program by program, with line numbers of the whole text. No
contract is derived for them, since a `CALL` can change variables, and outside `loan-processing-v1` there are no
line-based gap tests.

**Automatic translation** of such a source gives a bundle with one module per program, named from its
`PROGRAM-ID` (lower case, `-` as `_`, prefixed `cobol_` where that is not a safe module name); the entry program
is the bundle's entry. Copybooks are translated inside the programs that use them and are traced by
`source_map`, not turned into modules. A response whose modules do not match the programs one for one, whose
imports differ from the `CALL` graph, or whose rule lines cross programs is refused. The correspondence is
listed in the run's `limitations`. `data_items` can list the same name once per program.

**Size limit.** Translation uses the same 16,000-token allowance as a single file, for the request (counted in
bytes) and the answer together. About 4,800 of it is fixed overhead, so only small applications fit. A request
that is too large fails with `input_budget`; an answer that runs out of room is cut off and fails with
`invalid_response`. Nothing partial is accepted. Repair sends the COBOL and the candidate, so it reaches the
limit sooner.

A Python candidate with several modules is one `python_source` text:

```python
# verishift: python-bundle entry=main.py
# verishift: file=main.py
from fees.penalty import fee
print(fee(int(input())))
# verishift: file=fees/penalty.py
def fee(days):
    return 500 if days > 30 else 0
```

The first line makes it a bundle; without it the text is a single file, as before. Paths are relative identifier
names ending in `.py` (at most 120 characters, no Windows device names), at most 50, none shadowing a standard library module; `from __future__` only in the first
module. A bundle that breaks these rules, or has a module that does not parse, runs none of its code and counts
as not executed. Line numbers in rules and mutants count from the start of the whole text; a traceback counts
from the start of its module. A repair suggestion that changes the module list or entry is refused.

## Dependency graph

Listings are bounded: `edges` at most 5,000, `issues` and `unresolved` at most 500 (blocking first, then one
`issues_truncated` entry), 10 candidates per reference. `edges_total`, `issues_total` and `unresolved_total`
give the full counts. A module that needs more than 100,000 expanded lines gets `context_budget`; programs
beyond the graph's total budget are `supported: false` with `analysis_budget` and counted in
`programs_not_analyzed`.

`GET /api/projects/{project_id}/graph?snapshot_id=...` returns:

- `nodes` (files, with `kind`, `program_ids`, `entry_point`) and `edges` (`copy` and `call`, each with line,
  `status` and target paths);
- `call_cycles` and `copy_cycles` (lists of paths);
- `migration_order`: steps with callees first. Programs that call each other share a step (`cycle: true`).
  Each program lists `supported`, blocking `reasons`, `calls`, `copybooks` and `blocked_dependencies`;
- `unresolved` references and `order_complete`, false when a `CALL` or `COPY` could not be resolved (the graph
  may then be missing edges).

This is static analysis of the text. A program whose calls can all be linked is `supported`; one with a `CALL`
that cannot is refused with the codes above. The order is planning information.

## Candidate versions and stale writes

`GET /api/runs/{id}/versions` lists every candidate text with its origin (`supplied`, `pipeline`, `patch`,
`edit`, `repair`, `restore`, `checkpoint`, or `earlier` for text that predates v2). Send `expected_candidate_sha256` (the
`candidate_sha256` from `GET /api/runs/{id}/evidence`) with `POST .../reviews` and `POST .../candidate`; a
mismatch returns `409` with a string detail starting `stale:`.

## Restore and checkpoints

`POST /api/runs/{id}/versions/{version}/restore` `{"editor", "expected_candidate_sha256", "comment"?}` makes an
earlier candidate current again. History is kept: the restored text is a new version with origin `restore`,
evidence is cleared, a `needs_changes` review is recorded and verification is requested. An earlier approval
does not come back. Works for any run, with or without a project.

A checkpoint records each project run's candidate, suite hash, snapshot, decision and execution mode.

| Route | Body |
|---|---|
| `POST /api/projects/{project_id}/checkpoints` | `{"name", "created_by"}` |
| `GET /api/projects/{project_id}/checkpoints` | |
| `GET /api/projects/{project_id}/checkpoints/{checkpoint_id}` | adds `differs`, `current_candidate_sha256`, `suite_changed`, `runs_created_since` |
| `POST .../checkpoints/{checkpoint_id}/restore` | `{"editor", "expected_candidate_sha256s": {"<run id>": "<current sha>"}}` |

A checkpoint restore changes every run that differs, or none (a running run or a stale hash refuses the whole
request). Test suites are not restored; `suite_changed` lists where they moved on. Runs created later are left
alone. Snapshots are never modified and nothing is written to a source repository.

## Rules and contracts

`GET /api/runs/{id}/rules` returns each rule with `source_refs` (file and lines) and `verification_status`:

| Status | Meaning |
|---|---|
| `no_contract` | nobody has stated an executable expectation |
| `not_run` | contract present, no current execution evidence |
| `not_exercised` | no recorded test reaches it |
| `consistent_on_tested_inputs` | COBOL and candidate satisfy it on the recorded tests only |
| `candidate_violates_contract` | the Python differs from the stated rule |
| `reference_contradicts_contract` | the original COBOL differs; the contract or rule is wrong |

Always show `execution_mode` beside the status: `mock` is not real evidence, and `null` means nothing ran.

`POST /api/runs/{id}/rules/{rule_id}/contract` `{"reviewer", "contract"}`. Numbers are strings. Types:

```json
{"type": "range_rejection", "field": "rate", "min": "0", "max": "100", "accept_inside": false}
{"type": "conditional_amount", "output": "penalty", "then": "500.00", "otherwise": "0.00",
 "when": [{"field": "days", "op": ">", "value": "30"}]}
{"type": "rounded_product", "output": "interest", "factors": ["balance", "rate"], "divisor": "100",
 "scale": 2, "rounding": "ROUND_HALF_UP"}
{"type": "sum", "output": "total", "terms": ["balance", "interest", "penalty"]}
```

`rounded_product` and `sum` take an optional `when` list: the contract says nothing about a record unless every
condition holds.

Inputs are `balance`, `rate`, `days`; outputs `interest`, `penalty`, `total`. Truncation on overflow is not
modelled: such records are reported as unsupported.

Two more types describe `stdin-stdout-v1` programs. `inputs` names each value read, by 1-based input line, with
the digits its receiving field holds; an input that would be truncated or is not a plain number is reported as
unsupported.

```json
{"type": "line_decision", "inputs": [{"line": 1, "integer_digits": 5, "decimal_digits": 2, "width": 10}],
 "match": "any", "when": [{"input": 1, "op": "<", "value": "0"}, {"input": 1, "op": ">", "value": "100"}],
 "then": "OUT OF RANGE", "otherwise": "IN RANGE"}
{"type": "line_value", "inputs": [{"line": 1, "integer_digits": 5, "decimal_digits": 2}], "label": "T=",
 "then": {"operation": "product", "operands": [{"input": 1}, {"constant": "1.175"}], "divisor": "1"},
 "integer_digits": 7, "scale": 2, "signed": true, "rounding": "ROUND_HALF_UP"}
```

`operation` is `value`, `sum`, `difference` or `product`. An operand is `input`, `constant` or a nested
`expression`, whose optional `store` (`integer_digits`, `scale`, `signed`, `rounding`) truncates or rounds an
intermediate result as COBOL's receiving field would. `line_value` also takes `when`, `match` and `otherwise`;
both types take `also`, further OR-groups of comparisons that must each hold.
Lines are compared ignoring trailing spaces. A match shows consistency on the tested inputs, not equivalence.

`POST /api/runs/{id}/contract-proposals` asks Gemini for suggestions. They are returned with `"trusted": false`,
not stored, and used only if a person submits one.

## Rules extracted from the source

Two routes parse the COBOL itself. No model is involved and nothing is executed.

- `GET /api/projects/{project_id}/rules?module_path=...&snapshot_id=...`: before a run exists, with copybooks
  expanded. `complete: false` means the module has unsupported dependencies; no contracts are returned then.
- `GET /api/runs/{id}/extracted-rules`: the run's source. Each contract also carries `verification_status`
  and `evaluation` against the recorded executions.

These are separate from `GET /api/runs/{id}/rules`, which describes the rules Gemini listed during
translation. Do not merge the two without keeping their labels:

| Origin | How it is labelled |
|---|---|
| parsed from source | rule `extraction: "deterministic"`, contract `provenance: "derived_from_source"` |
| suggested by Gemini | `"model_proposed"`, `trusted: false`, never stored |
| submitted by a person | `"human_reviewed"` with `reviewer` |

Every extracted rule has `proven: false`. "Deterministic" means the same source gives the same result; it
does not mean the reading is correct. A `reference_contradicts_contract` status on a derived contract is an
extraction defect (or an input the contract vocabulary does not model) and should be reported.

A rule has `id` (`X-...`), `kind` (`validation`, `range_constraint`, `threshold`, `decision`,
`evaluate_branch`, `calculation`, `conversion`, `record_processing`), `paragraph`, `condition` (tree) and
`condition_text`, `guards`, `actions`, `otherwise`, `variables`, `lines`, `source_refs`, `reached_via`,
`semantics` (`supported` or `ambiguous`) with `reasons`, and `contracts`. The response also has
`data_items` (picture, sign, digits, 88-level values), `unsupported` (line and construct), `limitations`
(why no contract was derived) and `extractor` (version label).

**Rules** are listed for `IF`, `EVALUATE`, `PERFORM ... UNTIL`, `COMPUTE`, `ADD`, `SUBTRACT`, `MULTIPLY` and
`DIVIDE`. **Contracts** for a `loan-processing-v1` source are derived only when all of these hold; otherwise `limitations`
says what failed:

- the `loan-processing-v1` shape: one `UNSTRING` of four `|` fields, a `|SUCCESS|` line showing three amounts
  and a `|REJECTED|` line;
- no `GO TO`, `ALTER`, `SEARCH`, `SORT`, `EXIT`, `PERFORM THRU/VARYING/TIMES`, `SECTION`, `ON SIZE ERROR`,
  `AT END`, `REDEFINES` or `RENAMES`;
- inputs converted once by `FUNCTION NUMVAL` into signed level-01/77 variables large enough for the field;
- one validity flag, set to `"Y"` once per record, that alone guards the calculation;
- each amount assigned in the calculation paragraph in one of these forms: initial constant plus one guarded
  constant, an `IF`/`ELSE` pair of constants, a product of inputs divided by a power of ten, or a sum.

For other programs, `line_decision` and `line_value` are derived only for a single-paragraph, one-record program
using `ACCEPT`, `COMPUTE`, `MOVE`, `ADD`, `SUBTRACT`, `MULTIPLY`, `DIVIDE`, `IF`, `EVALUATE`, `DISPLAY` and a
final `STOP RUN`/`GOBACK`, with each numeric input converted once by `FUNCTION NUMVAL` into a signed variable:

- a unique literal displayed under nested `IF`/`EVALUATE` conditions that compare inputs with constants;
- `DISPLAY "label" variable` where the variable is built by unconditional arithmetic (division only by a
  constant), or set once per exclusive branch of one `IF`/`EVALUATE`.

An edited display field is accepted only if it can hold every digit and sign of its source. Loops, files,
`SIZE ERROR`, `REMAINDER`, division by a variable, conditions mixing AND and OR more deeply than a list of
OR-groups, `DISPLAY` with `ADVANCING` or `UPON` (and, for displayed-literal decisions, any `DISPLAY` that starts with
a variable), and anything else get no contract.

Range checks performed in another paragraph, `EVALUATE` tier tables and other arithmetic are listed as rules
without contracts. Extraction does not read outside one program and does not follow `CALL`.

Output is bounded: the first 2000 rules (a limitation says so), 20 `reached_via` sites per rule, and after 20
`WHEN` branches a later branch's guards are reported as unsupported instead of listing every earlier one.

To adopt a derived contract as a human expectation, submit it with
`POST /api/runs/{id}/rules/{rule_id}/contract` using the `X-...` id.

## Test proposals

`GET /api/runs/{id}/test-proposals` returns up to 30 unexecuted inputs with reasons. `expected` is filled only
from a reviewed contract; otherwise the oracle is COBOL execution. Derived, unreviewed contracts choose
boundary inputs only and never fill `expected`. To adopt proposals, `PATCH /api/runs/{id}`
with the full `test_cases` list including their `test_case` objects; this re-runs verification.

## Repair proposals

| Route | Body |
|---|---|
| `POST /api/runs/{id}/repair-proposals` | `{"expected_candidate_sha256", "background"?}` |
| `GET /api/runs/{id}/repair-proposals` | |
| `POST /api/runs/{id}/repair-proposals/{proposal_id}/apply` | `{"editor", "expected_candidate_sha256", "comment"?}` |
| `POST /api/runs/{id}/repair-proposals/{proposal_id}/reject` | `{"editor"}` |
| `POST /api/runs/{id}/repair-proposals/{proposal_id}/cancel` | `{"editor"}` |

Creating one needs current evidence with a mismatch or Python error. By default it is synchronous and can take
up to the Gemini request timeout. With `"background": true` it answers `202` with status `generating`; poll the
list. A generating proposal can be cancelled: the Gemini request is not recalled, its answer is discarded and
the attempt still counts. At most `VERISHIFT_MAX_REPAIRS` (default 2) attempts per candidate. Creating a proposal
changes nothing. Applying it makes a new candidate version, clears evidence, records `needs_changes` and requests
verification. `verification_after.status` is `pending`, `executed`, `incomplete` or
`not_executed` (with counts; `execution_mode` is `null` when nothing ran) or `superseded`. Statuses: `generating`, `proposed`, `applied`, `rejected`, `stale`, `failed`, `cancelled`.

## Errors on v2 routes

`{"detail": {"code", "message", ...}}`. Request-schema errors keep FastAPI's list form. A missing run is
`404 run_not_found` on v2 routes; the v1 run routes keep the string `"run not found"`.

| HTTP | Codes |
|---|---|
| 401, 403 | `unauthorized`, `forbidden_client`, `forbidden_host`, `forbidden_origin` |
| 413, 422 | `request_too_large`, `invalid_body` |
| 404 | `run_not_found`, `version_not_found`, `checkpoint_not_found`, `project_not_found`, `snapshot_not_found`, `file_not_found`, `rule_not_found`, `proposal_not_found` |
| 409 | `already_current`, `no_runs`, `repair_cancelled`, `run_not_ready`, `stale_candidate`, `stale_evidence`, `stale_proposal`, `no_mismatch`, `no_rules`, `repair_in_progress`, `attempts_exhausted`, `proposal_not_open` |
| 422 | `invalid_import`, `invalid_contract`, `unsupported_dependency`, `budget_exceeded` |
| 502 | `gemini_failed`, `invalid_proposal`, `repair_failed` |
| 503 | `gemini_unavailable` |

A repair generation and a queued or running run can each be cancelled.

## Re-verification and evidence revisions

### `POST /api/runs/{id}/translate`

Optional body `{"verify": false}` translates and stops: nothing is executed, no tests are needed, and the run ends
`pending` with `progress.stage: "translated"`; call `/reverify` with `test_cases` to verify it. Without a body (or with
`verify: true`) the full pipeline runs as before.

`POST /api/runs/{id}/reverify` also accepts `test_cases`, which replace the stored tests in the same request.

Queues translation of the same run: one that was never started, or whose translation failed. The source,
test cases, reviews and recorded AI usage are not changed. `202 {"run_id": 3, "translation": "queued"}`.
`404 run_not_found`; `409 run_not_ready` (already queued or running), `has_candidate`, `no_tests`;
`503 translation_unavailable` (no model is configured; nothing changes).

`GET /api/health` now also returns `translation: {available, model}`, so a client can block a modernization that
could not be translated. `available` says a translator is configured, not that the provider is answering.

### `POST /api/runs/{id}/reverify`

Body: `{"expected_candidate_sha256": "<sha256 of the candidate as read>"}`.
`202 {"run_id", "candidate_sha256", "reverification": "queued"}`; poll the run or its progress.

| Status | Code | Meaning |
|---|---|---|
| 404 | | no such run |
| 409 | `run_not_ready` | already queued or running |
| 409 | `no_candidate` / `stale_candidate` / `no_tests` | nothing to verify, or the candidate changed |
| 409 | `repair_in_progress` | a repair is being generated |
| 422 | | body invalid |
| 429 | `rate_limited` | only when a rate limit is configured |
| 503 | `verification_unavailable` | no worker; nothing was changed |

The same candidate and stored tests run again. No candidate version and no review is added, and Gemini is not
needed or called. The old reports are cleared while it runs, and targeted test generation is not repeated
(a limitation says so). A request queued at a restart resumes; one that was running ends `failed`.

### Evidence revision (breaking)

- `trust` (on run responses, the evidence view and the export) is
  `{server_generated, approval_eligible, approval_blockers, evidence_revision}`; the revision is `null`
  without server-generated evidence.
- **An `approve` must send `expected_evidence_revision`** along with `expected_candidate_sha256`: missing is
  `422`, different is `409 stale`. Read the run, show its evidence, then send the revision that was shown.
- A review records `evidence_revision`. An approval stops being `latest_human_decision` when the evidence is
  replaced, even by an identical result. Approvals made before this change stay current until the run's
  evidence is next generated. The review history is never edited.

### Mutation completeness

`evidence.mutation.completeness`: `{complete, limit_reached, planned, evaluated, killed, survived, timeout,
invalid, inconclusive, untested, not_rescored, score_denominator}`. `planned = evaluated + inconclusive +
untested`; `score_denominator = evaluated - invalid`; `not_rescored` mutants are part of `evaluated`. Never
present a score as complete when `complete` is false, or when `completeness` is `null` (not recorded).

### Source files

Run detail responses (not the list) may carry `source_files`: `[{path, language, role, sha256}]`, with `role`
`entry_point`, `program`, `copybook` or `module`. Paths are project-relative (`program.cbl` and `program.py`
for single sources). A module's `sha256` is that of its text inside the Python bundle (between its
`# verishift: file=` marker and the next), not of the whole `python_source`. Contents come from the existing
run and file endpoints.

### `unavailable` verdict (breaking for strict clients)

A stored `match` whose output holds replacement characters and no record of the raw bytes is shown as
`unavailable`, counted as errored, and blocks approval. The stored record is unchanged. Treat any verdict
other than `match` as not confirmed.

## Gap tests, usage, cancellation, limits

- **Gap tests** now also run for `stdin-stdout-v1` programs: inputs come from the thresholds the COBOL compares
  inputs with, and are accepted only when COBOL and candidate agree and the mutant differs. An `ACCEPT`
  whose input form is not established stops generation, and a limitation says why. `GET .../test-proposals` answers these
  programs too, with an `unsupported` list.
- Generated inputs (gap tests and test proposals) also accept: `ACCEPT` into an integer item (full-width digits),
  unsigned `NUMVAL` targets (never negative), and character items only compared with literals or displayed.
  Direct `ACCEPT` into an item with decimal places is refused; executable contracts still need signed `NUMVAL`.
- **Repair proposals** have a `context` object: `failing_case_ids`, `contract_violations` (with COBOL lines),
  `surviving_mutants` and `remaining_gaps`. Older proposals have `null`.
- `GET /api/runs/{id}/ai-usage` (also `ai_usage` in the export): operation, requested and reported model,
  duration, token counts, retries, outcome, estimated cost. Anything the provider did not report is `null`.
  Cost needs `VERISHIFT_GEMINI_INPUT_USD_PER_MTOK` and `..._OUTPUT_USD_PER_MTOK`; reported thinking tokens are priced as output. Cached answers add no row.
- Both responses carry `X-AI-Usage-Status` (a saved export keeps it in `provenance.limitations`; see INTEGRATION_GUIDE.md 4.8): `recorded` (nothing known missing), `pending` (rows the database
  refused wait in `<database>.usage-pending/` and are stored by a later read, job or restart) or `unavailable`
  (neither the database nor a file took them; remembered only until restart). A process killed during a job
  loses that job's unrecorded calls. Missing rows never mean zero tokens or zero cost.
- `POST /api/runs/{id}/cancel` `{"editor"}`: `cancelled` for a queued run, `cancel_requested` for a running
  one (`409 not_cancellable` otherwise). The run ends `failed` and cannot be approved. A sandbox execution or
  Gemini request already in flight is not terminated, and a run that is publishing may still complete: poll.
- **Checkpoint restore** takes `restore_test_suites` (default false); give `expected_candidate_sha256s` for
  those runs too. Responses add `suites_restored` and `suites_unavailable`; entries add `suite_restorable`
  (false for checkpoints made before this change). Database checkpoints are not Git commits.
- `GET /api/runs` takes optional `limit` (1-200) and `offset`; `X-Total-Count` gives the total.
- **Rate limit:** off by default. `VERISHIFT_RATE_LIMIT_PER_MINUTE=N` limits run creation, execution, re-verification, repair,
  contract proposals and imports per client address (`429 rate_limited`, `Retry-After`). It is per process,
  resets on restart, and behind a proxy all clients share one address.
- Dependency `module` results add a one-sentence `explanation`.

**Mainframe:** the connector stays direct z/OSMF REST. No Zowe adapter: the CLI would need a subprocess outside
the sandbox, which the backend's security rule forbids, and the SDK is not installed or testable here.


For a run left translated and unverified with no test cases, saving or restoring a candidate returns
`"reverification": "no_tests"`: nothing is queued, and `reverify` with `test_cases` verifies it.
