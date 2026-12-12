# Phase 8B: pinned initial dataset integration

Dataset branch: `origin/member2/loan-processing-evaluation`.
Resolved and fetched without merging: **`df13c3568b8d4aa5e105557a54b7d99154f57f69`**.
Only the following three dataset paths were read. Hashes are SHA-256 of exact Git blob
bytes, before any Windows newline conversion:

| Selected path | Bytes | SHA-256 |
|---|---:|---|
| `samples/loan_processing.cob` | 3193 | `b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013` |
| `samples/business_rules.json` | 4276 | `c111e4e80338d7f73ca3eec8eb512f1cc6ba0ff1ad1a0e8cda75f03d92ff3bb2` |
| `evaluation/initial_tests.json` | 1660 | `d88bb06ff1f9448c3b7a638cb2d99f6d0bfd9965b35d3c11e23ead63509f3026` |

These blobs match the previous permitted development fixtures byte for byte. The foundation
preparation pin now names the published finalized dataset commit. The public execution/report
schemas remain pinned to Rachana's infrastructure commit
`41b831cd691041044ad442172ccb74afc21c4d6c`; no branch merge or schema change occurred.

## Actual initial suite and source mappings

The initial JSON object has `suite_name`, `description`, and `tests`. Its **10** rows contain
`test_id`, `input`, `rule_ids`, and `origin`. Identifiers are unique `T-001` through `T-010`;
every origin is `initial`. Each input is one nonterminated pipe-delimited record. There are
no expected outputs, candidate programs, file inputs, or requested output files.

`app.pipeline.adapters.initial_cases` produces the existing `app.schemas.TestCase` objects.
For every row, stdin is exactly `input + "\nEND\n"`, preserving the original input text.
For example, T-001 becomes `L001|10000.00|5.00|10\nEND\n`. It contains exactly one END record
and a final LF. Preterminated and multiline fixture rows are rejected by this adapter;
they are not silently given a duplicate terminator.

The source contains **136 lines**. `app.pipeline.adapters.rule_contracts` maps the six rules
to existing internal `RuleContract` objects and validates their one-based COBOL line anchors.
The full descriptions, variables, conditions, expected-behavior prose, domain and boundary
metadata are retained. These descriptions are source-linked context, not observed outputs.

| Rule | Name | COBOL line anchors |
|---|---|---|
| R-001 | Input Record Validation | 48, 60, 62, 78 |
| R-002 | Numeric Range Validation | 80, 96 |
| R-003 | Interest Calculation | 113, 116 |
| R-004 | Overdue Penalty | 113, 120 |
| R-005 | Total Due Calculation | 109, 111, 122, 123 |
| R-006 | Batch Record Processing | 33, 41, 43, 44, 106 |

All test annotations reference existing rules. Initial annotations name R-001/R-002 for
all cases and R-003 additionally for T-003/T-005/T-007/T-009. No initial annotation names
R-004/R-005/R-006; annotation presence or absence is not measured rule coverage.

## Domain compatibility and limitations

Member 2 confirms nonempty IDs up to 10 characters, balance 0.00..999999999.99, rate
0.00..100.00, integral overdue days 0..9999, at most two decimal places for balance/rate,
and calculated total at most 999999999.99. The wire format is pipe-delimited with explicit
END termination. Financial parsing uses Decimal from text, never binary float.

All ten published cases fit this normal business domain and the existing conservative
adapter subset. No invalid-record rejection cases are included in the prepared payload.
The frozen `ProtocolSpec`/`LoanRecord` retain a balance ceiling of **499999749.99** and
ASCII alphanumeric, underscore or hyphen IDs of length 1..10. Consequently, the full
confirmed Member 2 domain is **not yet supported** by these adapters. A larger safe balance
at a low rate can be valid business input yet unsupported by the current adapter. This
must not be labeled an invalid-record business rejection. Widening that shared contract
requires a separate integration decision and regression validation; it was not done here.

Existing `parse_record` plus `serialize_records` supports multiple records in a public
TestCase with one final END and preserved order. This was checked using two initial records
without altering the published ten-case suite. The fixture adapter itself still accepts
one record per row. No support is claimed for ID truncation, fractional-day truncation,
excess precision, EOF termination, or fixed-width overflow behavior. Unsupported cases
must be flagged, not guessed.

## Reproducible RunCreate preparation

From the repository root in Windows PowerShell, using the existing Python 3.11.18 environment:

```powershell
git fetch origin member2/loan-processing-evaluation
git rev-parse 'df13c35^{commit}'
.\.integration\venv311\Scripts\python.exe tools/prepare_foundation.py
.\.integration\venv311\Scripts\python.exe tools/prepare_dataset.py
```

Verify the resolved full hash against the pin above. On a new machine, first install the
foundation requirements into a Python 3.11 environment and obtain both pinned Git commits;
the scripts do not fetch dependencies automatically. Use that environment's Python path.

`tools.prepare_dataset.build_run_create(blobs: dict[str, bytes]) -> app.schemas.RunCreate`
uses only the existing adapters and public schema. `blobs` must contain exactly the three
paths above. It supplies the original COBOL source, ten initial TestCases, and the six
RuleContract JSON metadata objects (empty Python line anchors because no candidate exists).
It checks exact rule IDs and test-to-rule references. `python_source` is explicitly **null**;
`unsupported_constructs` is null pending actual modernization. No Python reference is read
or included, and no test expected outputs are fabricated.

`tools.prepare_dataset.prepare_dataset(root: Path = ROOT, output: Path | None = None) -> dict`
reads the three raw blobs from the resolved full commit and writes these ignored artifacts:

- `.integration/dataset-df13c35/run_create.json`: production-compatible RunCreate JSON.
- `.integration/dataset-df13c35/manifest.json`: provenance, hashes, counts and domain limitations.

Payload validation can be repeated with `RunCreate.model_validate_json(path.read_bytes())`.
The preparer validates through RunCreate before writing. It makes no backend POST, creates
no persisted run, initializes no Gemini client, and executes no program. Rachana's existing
run-creation path should validate and persist this payload, then invoke the initial
modernization trigger with `python_source is None`; see [PIPELINE_INTEGRATION.md](PIPELINE_INTEGRATION.md).
The actual sandboxed COBOL runtime remains the behavioral oracle.

Reproducible fingerprints:

- Source: `b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013`.
- Adapted suite: `a2e7ab070568491c10fbe7aa3a9300dfd6a21636f521687e38b6438e4df55457`.
- Written RunCreate JSON: `ec9e99d8d9b03d19781754c4b2359f06191b169f80c1c810d1551ee059851e5b`.

The suite fingerprint reuses `app.pipeline.review.test_suite_sha256`: SHA-256 of UTF-8
JSON for ordered TestCase model dumps, sorted keys, compact separators, ensure_ascii=False.
The payload fingerprint covers the exact UTF-8, sorted-key, two-space-indented JSON bytes
with one trailing LF written by the preparer. This differs from the raw initial JSON hash.

## Validation and independence

Python **3.11.18**: **220 passed, zero skipped, zero failures/errors** in 8.75 seconds for
`backend/tests/pipeline`: the existing 207 tests plus 13 dataset-contract tests. New checks
cover exact pinned content/schema/stdin, six source mappings, valid Decimal inputs,
deterministic artifacts, restricted Git blob reads, inconsistent metadata rejection,
existing multi-record serialization and the documented conservative-domain gap.
No public schema, core contract, executor interface, or adapter implementation was changed.
Compilation checks and `pip check` passed; `git diff --check` passed. `.env` remains ignored
and untracked; its contents were not read. The payload and manifest are ignored local artifacts.

Files changed in this phase: `tools/prepare_foundation.py`, `tools/prepare_dataset.py`,
`backend/tests/pipeline/test_dataset_contract.py`, `docs/PHASE_8B_DATASET_INTEGRATION.md`,
`docs/PHASE_1B_FOUNDATION.md`, `docs/PHASE_6_7_FOUNDATION.md`, and
`docs/PIPELINE_INTEGRATION.md`. Existing pending Phase 8A changes were preserved.

Member 2's **42 successful COBOL/Python reference comparisons** are owner-reported reference
validation evidence. They were not independently reproduced here and are not measured
VeriShift performance or behavioral equivalence. No new Gemini request or runtime execution
was made during Phase 8B. The earlier structured-modernization smoke evidence remains a
separate claim with `runtime_execution: not_run`.

Evaluation independence is procedural in this public repository. Reference Python, reference
tests, held-out cases/defects, evaluation scripts/results and other independent assets remain
accessible but were not inspected or modified. The preparer/test allowlist contains only
the three approved dataset paths; no reference program enters candidate-generation context.

Production dependencies remain teammate-owned: persistence/RunStore and Executor adapters,
background trigger wiring and cross-worker scheduling consistency, combined backend testing,
and Rachana's Linux-filesystem UID 10001 writable-mount correction documented in Phase 8A.
Windows Docker's accepted nine-test result is unchanged; WSL remains seven passed/two failed,
not native Linux host validation. Broader-domain support needs an explicit later contract
revision. Production integration is pending these dependencies; this phase prepares inputs.
