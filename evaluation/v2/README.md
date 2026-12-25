# v2 held-out evaluation set

Three COBOL programs with seeded defects, for measuring whether a test suite detects behaviour changes.
The frozen V1 benchmark in the parent folder is separate and unchanged.

## Provenance and independence

- All programs, references, defects and cases are original work written for this repository in December 2026.
  No third-party code or data is included; they are under the repository's terms.
- They were written with Claude by the same person who implemented the v2 extractor and extended mutation
  operators. **This limits their independence.** Treat results as indicative. For an independent measurement,
  someone else should add programs or defects.
- Neither the rule extractor nor the mutation operators were run on these programs while writing them.
- The expected lines were derived by hand from the COBOL rules and checked against the Python references on a
  host without a COBOL compiler. **They have not yet been checked against GnuCOBOL**, and the programs have
  not been compiled. The first real run decides: COBOL is the oracle.

## Programs

All three use the `loan-processing-v1` input and output protocol, so VeriShift can translate them, with
different business rules. Output columns keep their protocol names but not their loan meaning.

| Program | Rules exercised |
|---|---|
| `tiered_late_fee` | `EVALUATE` tiers, day boundaries, truncation, rounding, a cap, range rejection, record counting |
| `daily_accrual` | two copybooks, half-up rounding on a daily basis, grace period, minimum fee, rounding order |
| `settlement` | credit balances, discount and fee thresholds, repeated-record rejection (state across records) |

## Layout

- `initial_suite.json`: may be given to the system being evaluated.
- `heldout_suite.json`, `expected.json`, `defects/`: **must not** be given to it, used to tune it, or read
  while changing it.
- `defects.json`: category and description of each seeded defect.
- `manifest.json`: hashes of the frozen files. A change makes a new dataset version and must be stated.
  Do not change a case or defect because a system missed it.

Development fixtures are in `samples/v2/` and are not part of this set.

## Running

Docker and both sandbox images are required; from the repository root:

```
python evaluation/v2/run_evaluation.py
```

The runner first checks that COBOL, `reference.py` and the expected lines agree. A program with any
disagreement is not scored. Then each defect is run against each suite; a defect is detected when a usable
execution differs from COBOL in stdout or stderr. Execution errors are counted separately and are not
detections. Results go to `evaluation/v2/results/`.

To measure the suite VeriShift builds:

1. Create a run from `program.cbl` (for `daily_accrual`, import the folder's `.cbl` and `.cpy` files as a
   project) with that program's `initial_suite.json` as `test_cases`.
2. Let the run finish, adding the generated tests you would accept.
3. Save `GET /api/runs/{id}/export` and run
   `python evaluation/v2/run_evaluation.py --suite daily_accrual=export.json`.

`--consistency` runs the references and defects with the host Python only. It checks the dataset against
itself and is **not** an evaluation result.
