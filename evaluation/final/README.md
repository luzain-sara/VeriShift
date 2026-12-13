# Independent Docker benchmark ? final reproduced evidence

**Original 10 tests: 2/6 detected (33.33%). Strengthened 14 tests: 4/6 detected
(66.67%). Improvement: 33.33 percentage points. Execution errors: 0.**

This is a newly reproduced evaluation of six independent seeded defect variants. It is
separate from both the historical core six-mutant strengthening replay and production run 4.
The coincident 4/6 final count does not make the two defect/mutant sets identical.

## Frozen provenance

- Dataset commit: `02ff526db76ae35a39d14ae0507e21e88ff28864`.
- Release execution SHA: `ee1a57aa7327f90656bfd6d75abe22b68b4aa7ae` plus the explicitly
  fingerprinted uncommitted evaluation harness. Core/frontend/backend code unchanged.
- `inputs/initial_suite.json` and `inputs/strengthened_suite.json` are byte-identical copies
  from the original core worktree's read-only `.integration/evaluation-handoff.zip`.
- Original canonical suite SHA256: `a2e7ab070568491c10fbe7aa3a9300dfd6a21636f521687e38b6438e4df55457`.
- Strengthened canonical suite SHA256: `19d929207d1dfb714fe8bf35e4c562460e19e6dc0f229588bebbd88297a5aabf`.
- The same original ten cases occur in the same order without modifications; four generated
  cases follow. Test IDs, origin metadata, stdin, files and END boundaries are preserved.
- COBOL executed-source SHA256: `b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013`.
- `manifest.json` records ZIP/raw/canonical suite hashes, published Git blob hashes,
  worktree raw hashes and executed UTF-8/LF hashes for all six defects and other frozen assets.
  Git CRLF conversion is recorded separately from executed-source content. Before/after
  checks confirmed no frozen asset changes. `inputs/HANDOFF.md` preserves the original handoff.

## Identical comparison policy and reference validation

Policy: `ordered-exact-RESULT-v1`, identical for original and strengthened suites. Each
original TestCase executes separately through the existing authoritative sandbox. Cases
are never concatenated, deduplicated or matched to loan IDs: the original suite case ID
indexes its own ordered output transcript. Repeated loan IDs and multiple RESULT records
within a case remain ordered and distinct.

Scoring compares every character in every ordered RESULT line, including loan ID, state,
financial fields and numeric formatting; stderr and captured output files are also exact.
Missing/extra RESULT lines are mismatches. Non-ok status, nonzero exit, truncation, malformed
RESULT, infrastructure and compilation failures are errors, never successful equivalence
or semantic detections. All six defects stay in the denominator even if an error occurs.

Prompt lines and BATCH_COMPLETE/RECORDS_PROCESSED summaries are excluded **only from this
independent semantic score**. Every defect version omits prompts and prints an unpadded
record count. Strict full-channel comparison therefore differs for all six defects even
on initial inputs. Reporting those incidental differences as six semantic detections would
be misleading. Raw channels and exact-channel comparison flags are preserved in the evidence.
The frozen core ComparisonPolicy and historical exact-policy results were not changed.

The correct published Python reference first matched original COBOL on **all exact
channels**, not just the RESULT projection: 10 initial, 14 strengthened, 20 reference and
12 held-out comparisons. These are **56 comparisons / 46 unique case IDs**, because the
original ten occur in both frozen suites. This independently reproduces the published
42-case reference comparison and adds the four generated cases. No defective candidate
was scored until all reference checks passed. It does not prove universal correctness.

The 10/14 suites contain normal valid business inputs. The reference/held-out datasets
also include invalid-record rejection characterizations; those are not relabeled as normal
valid inputs. Larger valid business balances in R-TEST-013 and R-TEST-019 are reference
validation cases, not a claim that conservative core generation supports those balances.

## Actual defect outcomes

| Defect | Original 10 | Strengthened 14 | Strengthened witness test IDs |
|---|---|---|---|
| D-001 ? Penalty threshold >=30 | undetected | detected | G-a29b89e65820b80d |
| D-002 ? Penalty amount 300 | detected | detected | T-003, T-005, T-007, T-009 |
| D-003 ? Interest divisor 1000 | detected | detected | T-001, T-002, T-003, T-004, T-005, T-006, T-007, T-008, T-009, T-010, G-a29b89e65820b80d |
| D-004 ? ROUND_DOWN | undetected | undetected | None |
| D-005 ? Negative balance validation removed | undetected | undetected | None |
| D-006 ? Zero-balance record skipped | undetected | detected | G-adb42d1b43efadd6, G-0da83e307970480f |

D-004 and D-005 remain undetected: the frozen generated cases do not add a half-cent rounding
case or negative-balance rejection case. No suite was changed to improve this result.
All witnesses are in `results.json`; exact stdin and raw execution channels are in `raw/`.

Representative newly detected witnesses:

- D-001, `G-a29b89e65820b80d`, input `L001|10000.00|5.00|30\nEND\n`.
  COBOL: `RESULT|L001|SUCCESS|500.00|0.00|10500.00`.
  Defect: `RESULT|L001|SUCCESS|500.00|500.00|11000.00`.
- D-006, `G-adb42d1b43efadd6`, input `L001|0.00|5.00|10\nEND\n`.
  COBOL: `RESULT|L001|SUCCESS|0.00|0.00|0.00`.
  Defect emits **no RESULT record**. `G-0da83e307970480f` is a second witness.

Existing detections retain their original witnesses: D-002 at T-003/T-005/T-007/T-009;
D-003 at all ten initial IDs (plus the threshold-generated case in the strengthened suite).
No execution error or truncated result was counted as a detection.

## Execution cost, isolation and cleanup

Measured benchmark duration: **276.547 seconds**. Summed sandbox-reported execution and
compile durations: **269.247 seconds** (not CPU seconds or a billing metric). Workload:
**256 case executions** (56 COBOL, 200 Python), **4 COBOL compilation batches**. These are
observed request counts, not provider-token usage. Gemini requests: **0**.

Configured limits: 256 case executions, 4 compilations, 900 seconds wall budget,
10 seconds per case and 60 seconds per compile. Each admitted batch must fit its
worst-case execution time within the remaining wall budget. No retries or mutation loops.

Python host: 3.11.18. Docker Desktop 29.10.1, Linux containers on the Windows/WSL2 backend.
Images and immutable IDs are recorded in `results.json`. This is not native Linux-host QA.
The existing sandbox supplies per-case containers, UID 10001, network none, read-only root,
minimal source/work mounts, dropped capabilities and resource/output/timeout limits.
The repository and credential files are never mounted into evaluated containers. Candidate,
reference and defect programs never run on the host.

Container inventory: **0 before / 0 after**. Same two pre-existing sandbox temp directories
before/after; **0 new**. Frozen suites, six defects and reference business logic are unchanged.

## Necessary harness corrections

Only `evaluation/independent_docker_evaluation.py` and its synthetic-transcript regression
tests were changed; no core, authoritative executor or public schema was modified.

1. Removed whole-repository Docker mounts/custom runner; reused the existing sandbox.
2. Preserved case boundaries/END and IDs instead of flattening inputs and assuming that
   test IDs such as T-001 equal printed loan IDs such as L001.
3. Validated the correct reference on exact channels before scoring defects.
4. Declared the RESULT projection explicitly and retained full raw channels/strict results.
5. Enforced immutable asset/suite bindings, budgets, fixed denominators, separate errors,
   raw witnesses, image IDs and before/after cleanup inventories.
6. Derived percentage-point gain directly from integer counts. The first serialized report
   subtracted already-rounded percentages (33.3334 pp); the corrected exact-count derivation
   is 33.3333 pp. `report_postprocessing` retains both values and both harness fingerprints.
   No program, witness or outcome was rerun or changed for this reporting-only correction.
   The reproduction harness also permits verified Git CRLF/LF conversions without accepting
   changed source content. Raw hashes remain part of each run's immutability checks.

## Reproduce without Gemini

Use Python 3.11, installed backend requirements and both sandbox images from the root README.
Run from repository root (PowerShell). The output directory already contains the frozen
inputs and manifest; no access to the original core worktree is required for reruns:

```powershell
.venv\Scripts\python.exe -m pytest -q evaluation/test_independent_docker_evaluation.py --basetemp=.integration/evaluation-unit-UNIQUE
.venv\Scripts\python.exe evaluation/independent_docker_evaluation.py
```

Replace UNIQUE with a fresh identifier. Docker must be reachable; missing Docker/images,
reference disagreement, exhausted budgets or integrity failures exit nonzero. No fake
runner, host fallback, Gemini call or secret is required. Rerunning overwrites the raw/result
files in `evaluation/final/`; first preserve this evidence checkpoint if comparing hosts.
`artifact-manifest.json` describes this recorded snapshot; regenerate it for a new run rather
than implying a rerun has the original file hashes or measured durations.

## Limits and evidence independence

Only six deliberately seeded defects and two small frozen suites are scored; this is not
real-world accuracy or full behavioural equivalence. Evaluation independence is procedural:
the public assets were kept out of core development/generation and were inspected here only
after explicit final-evaluation authorization. No Gemini prompt, core algorithm or candidate
was tuned from these results. The generated suite predates this evaluation.

The published defect versions also share older transcript/overflow handling relative to
the latest corrected reference. The policy controls known transcript differences; none of
the frozen 10/14 inputs exercises numeric overflow, so this benchmark makes no claim about
isolating overflow defects. Owner-supplied held-out rule annotations were preserved;
scoring binds actual program outputs and immutable defect file IDs, not those annotations.

The original `evaluation/results.json` remains untouched as Member 2's combined-suite
report. Its 6/6 figure is not this original-versus-strengthened result. Production run 4
still has 10/10 matches, 2/6 core mutants killed, zero generated tests and no human review.
