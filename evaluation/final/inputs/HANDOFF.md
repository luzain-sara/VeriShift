# VeriShift evaluation handoff: loan-processing test suites

For: Vaishnavi (independent evaluation). From: Luzain (core). Prepared 2026-12-13.

## Files
| File | Cases | Canonical suite SHA256 |
|---|---|---|
| `initial_suite.json` | 10 (`origin: "initial"`, `T-001`..`T-010`) | `a2e7ab070568491c10fbe7aa3a9300dfd6a21636f521687e38b6438e4df55457` |
| `strengthened_suite.json` | 14 = the same 10 initial cases, in the same order, + 4 `origin: "generated"` cases | `19d929207d1dfb714fe8bf35e4c562460e19e6dc0f229588bebbd88297a5aabf` |

The strengthened suite is the **historical validated Docker replay suite** from the core
checkpoint (`f962f562c3cc3d81ec15deb1260af78e580e5811`, replay `20261213T053000241535Z`).
It is NOT the result of a fresh run of the integrated application, and it was produced for one
specific Gemini candidate (below). Do not describe it as an integrated-application result.

## Format
Each file is a JSON array of `app.schemas.TestCase` objects with exactly these fields:
`id`, `stdin`, `files` (always `{}`), `output_files` (always `[]`), `origin`, `rule_ids`,
`description`. Every `stdin` is one loan record `ID|BALANCE|RATE|DAYS` followed by `\nEND\n`.
Files are byte-identical copies of the replay's `suite-initial.json` / `suite-strengthened.json`.

Suite hash: SHA256 of `json.dumps(cases, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`
encoded as UTF-8, where `cases` is the array exactly as stored (this matches
`review.test_suite_sha256`). Both hashes were recomputed from these files and match.

## The 4 generated cases (accepted: COBOL ran ok, candidate agreed, targeted mutant distinguished)
| ID | Input record | Rules | Targeted mutation (on the candidate) |
|---|---|---|---|
| G-adb42d1b43efadd6 | `L001\|0.00\|5.00\|10` | R-002 | `bal_dec < 0` -> `<= 0` |
| G-0da83e307970480f | `L003\|0.00\|4.50\|40` | R-003, R-004 | `bal_dec > 0` -> `>= 0` |
| G-474fe038b8ae0c17 | `L001\|10000.00\|0.00\|10` | R-002 | `rate_dec < 0` -> `<= 0` |
| G-a29b89e65820b80d | `L001\|10000.00\|5.00\|30` | R-004 | `days_dec > 30` -> `>= 30` |

Mutation scores (0/6 -> 4/6 on identical mutants) are strengthening evidence, not defect-detection accuracy.

## Execution context (for reproducibility)
- Reference: original COBOL, SHA256 `b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013`
  (dataset `df13c3568b8d4aa5e105557a54b7d99154f57f69`). Expected outputs are NOT stored: run the COBOL.
- Frozen candidate the replay used (hash only; source deliberately not included):
  `32d10b548efb5a99230bcee0c80197679599080366e4b8903d636bc9b12c3b00`.
  Result then: 14/14 matched, 0 mismatched, 0 errors, `execution_mode: docker`.
- Sandbox: infrastructure commit `41b831cd691041044ad442172ccb74afc21c4d6c`, Docker Desktop 29.10.1 (Windows, WSL2),
  isolated mode (batch off), non-root user, images `verishift-{cobol,python}:phase8a-41b831c`.
- **Comparison policy: exact** (`ComparisonPolicy()`: no allowed normalizations), comparing status, exit code,
  stdout, stderr and output files. Original COBOL is the reference.

## Domain and usage notes
- Cases stay inside the conservative generation domain (ASCII IDs 1-10 chars, balance 0..499999749.99,
  rate 0..100, integer days 0..9999, at most 2 decimals, explicit END). Do not label larger valid
  business balances as invalid; label them unsupported by current adapters.
- If you add held-out cases, label them `origin: "heldout"`; do not relabel them as `initial`.
- Report matched / mismatched / errored / unsupported counts separately; a timeout or crash is never a match.
- No held-out assets, candidate source, credentials or logs are included here.
