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
- `manifest.json`: the frozen dataset `verishift-v2-heldout-1` (data as of commit `2529261`): hashes of every
  file under `programs/`, and the limitations below. A change makes a new dataset version and must be stated.
  Do not change a case or defect because a system missed it.
- `independent/`: defects written by other people, reported separately. See [independent/README.md](independent/README.md).
- Independently written **programs, cases and defects** go in their own folder, run with `--dataset`: see
  [EXTERNAL_DATASETS.md](EXTERNAL_DATASETS.md). `example_dataset/` is synthetic and only tests that loader.

## Limitations

- Three programs, all using the `loan-processing-v1` protocol, with 24 seeded defects: a small sample.
- Written by the author of the tools under test (see above).
- Expected lines were derived by hand and never checked against GnuCOBOL.
- Defects are seeded in hand-written references, not observed in model translations.
- Detection compares stdout and stderr only.
- The backend records neither token usage nor which Gemini model translated a run.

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
   `python evaluation/v2/run_evaluation.py --suite daily_accrual=export.json --model <GEMINI_MODEL>`.

## Results

Written to `evaluation/v2/results/<time>.json` and rewritten after each program, so an interrupted run keeps
what it measured (`complete: false`). The exit code is 0 only when every program was scored, 1 otherwise, and
2 (`NOT RUN`, no file) without Docker.

| Field | Content |
|---|---|
| `execution_mode`, `docker`, `images` | always `docker`, the configured sandbox (whether each program ran is in its `status`); server version and exact image ids |
| `commit`, `worktree_modified`, `dataset_sha256`, `harness_sha256` | what was measured, with what |
| `model` | the model as declared with `--model`; `token_usage` is always null |
| `programs.*.status` | `scored`, `not_scored` (COBOL, reference and expected lines disagree) or `failed` |
| `programs.*.compile` | GnuCOBOL status, stderr and time |
| `programs.*.suites_info` | case count and suite SHA-256 |
| `programs.*.suites` | per defect: `detected`, `undetected` or `execution_error`, witnesses, errors, defect hash |
| `programs.*.independent` | the same for independent defects, or null |
| `programs.*.submitted` | from each `--suite` file: candidate and suite hashes, whether its COBOL matches, execution mode, mutation outcomes, unsupported constructs, limitations, held-out inputs it contained, and how its candidate compares with COBOL |
| `programs.*.execution_ms`, `wall_seconds` | measured time |

A submitted run whose own `execution_mode` is `mock` contributes only its inputs: its reports are not evidence.

`--consistency` runs the references and defects with the host Python only. It checks the dataset against
itself and is **not** an evaluation result.
