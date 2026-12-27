# External evaluation datasets

For programs, cases and defects written by someone other than the author of VeriShift's evaluation material. A
dataset is a folder with a `dataset.json`. It can live anywhere; the frozen v1 and v2 datasets are not touched and
their results are written separately.

```
python evaluation/v2/run_evaluation.py --dataset path/to/folder --validate   # any machine; nothing runs
python evaluation/v2/run_evaluation.py --dataset path/to/folder              # needs Docker and both images
```

[`example_dataset/`](example_dataset/) is a **synthetic** example that exists only to exercise the loader. Do not
use it, or results from it, as evaluation material.

## For an independent measurement

1. The author did not write VeriShift's extractor, mutation operators or frozen set.
2. Derive the expected outputs by hand, from the COBOL, before any run.
3. Commit the folder before the first run. The results file records whether it was committed unchanged.
4. Do not give the dataset's cases to the system being measured, and do not change VeriShift because of a case.
   If you must, say so and treat that case as development data from then on.

## `dataset.json`

```json
{
  "schema_version": "1",
  "dataset": "a-short-name",
  "author": "your name or role",
  "description": "what it covers and how expected outputs were derived",
  "synthetic": false,
  "programs": [
    {
      "name": "program-name",
      "source": "program-name/program.cbl",
      "copybooks": ["program-name/copybooks/RATES.cpy"],
      "cases": "program-name/cases.json",
      "candidates": [
        {"id": "ref", "file": "program-name/reference.py", "kind": "reference"},
        {"id": "translation-1", "file": "program-name/translation.py", "kind": "candidate"},
        {"id": "D01", "file": "program-name/d01.py", "kind": "defect",
         "category": "boundary", "description": "one sentence: what behaves differently"}
      ]
    }
  ]
}
```

| Key | Rules |
|---|---|
| `dataset`, program `name`, candidate and case `id` | letters, digits, `.`, `_`, `-`; unique, case ignored |
| `source` | `.cbl`, `.cob` or `.cobol` |
| `copybooks` | `.cpy` or `.copy`; every `COPY` must resolve to exactly one of them |
| `cases` | `.json`, a list of 1 to 500 cases |
| `candidates` | optional, `.py`. At most one `reference`; `defect` needs a reference, a `category` and a `description`; `candidate` is any implementation to compare, such as a saved translation |

Paths are relative to the folder and must stay inside it. Files are UTF-8 text of at most 500,000 bytes. Unknown
keys are errors, so a misspelt key cannot be silently ignored.

## Cases

```json
[
  {"id": "over-limit", "stdin": "A1|100.00|5.00|31\nEND\n",
   "expected_stdout": "RESULT|A1|...\n", "description": "optional"}
]
```

| Key | Meaning |
|---|---|
| `id` | required |
| `stdin` | standard input |
| `expected_stdout` | optional: the whole output, compared with the COBOL's. Line endings and final newlines are ignored; spaces are not |
| `files` | optional input files, name to text, placed in the working folder |
| `expected_files` | optional output files, name to text, compared like `expected_stdout` |
| `output_files` | optional further output files to read back and compare between COBOL and Python |

Without expected values the COBOL output is simply taken as correct, and the results say how many cases had one.

## What happens

For each program, in the sandbox only (nothing from a dataset runs on the host):

1. Copybooks are expanded with the product's resolver. A program it cannot express as one source (external or
   dynamic `CALL`, `EXEC SQL` or `CICS`, a missing or ambiguous copybook) is `unsupported` and not run.
2. The COBOL runs. Its real output is the oracle. A case where it exits non-zero, times out or is truncated makes
   the program `execution_error`, and nothing else is scored.
3. The oracle is checked against the expected values, then the reference against the oracle. Any disagreement
   means `not_scored`: the disagreements are listed with the COBOL's actual output.
4. Every other candidate runs. A defect is `detected` when a usable run differs from the COBOL in stdout, stderr or
   a declared output file.

To measure a suite VeriShift built, add `--suite <program>=<run export.json>` (and `--model` for the translating
model). Defects are scored against that suite, the run's candidate is compared on your cases, and
`heldout_inputs_present` names any of your inputs already in the suite, which would mean it was not blind.

A detection rate is `detected / (detected + undetected)`. A defect that ended in `compile_error`,
`execution_error`, `infrastructure_error` or `unavailable_evidence` is in neither number: report those counts beside
the rate. `unavailable_evidence` means nothing could be concluded: output bytes were lost in decoding, or neither side
wrote a declared output file. A Python
file that does not parse is launched but runs none of its code, so it is not in `case_executions_ran`.

## Results

`evaluation/v2/results/external-<dataset>-<time>.json` (change with `--output`), rewritten after each program.
Exit code 0: every program `scored`. 1: something was not. 2: no Docker, nothing written. An invalid dataset
stops with `invalid dataset: ...` before anything runs.

| Field | Content |
|---|---|
| `dataset` | name, author, `synthetic`, whether committed, SHA-256 of every file and of the set |
| `commit`, `worktree_modified`, `harness_sha256`, `docker`, `images`, `model` | what measured it |
| `programs.*.status` | `scored`, `not_scored`, `compile_error`, `execution_error`, `infrastructure_error`, `unavailable_evidence`, `unsupported`, `failed` (the runner itself) |
| `programs.*.cases` | totals and suite SHA-256; `unsupported_cases` lists cases the sandbox cannot run, with why |
| `programs.*.candidates` | SHA-256 and `matches`/`differs` or `detected`/`undetected`, or `compile_error`/`execution_error`/`infrastructure_error`/`unavailable_evidence`, with witnesses and errors |
| `programs.*.execution` | `real_sandbox` or `not_run`, and how many case executions really ran |
| `summary` | counts, with `compile_errors`, `execution_errors`, `infrastructure_errors`, `unsupported`, `unavailable_evidence`, `not_scored` and `failed` listed separately |

A host-side timeout is counted as an execution: the sandbox does not confirm the program had started.
