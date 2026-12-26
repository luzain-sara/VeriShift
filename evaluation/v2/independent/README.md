# Independent defects

For defects written by someone who did not write the frozen set, the extractor or the mutation operators.
They are evaluated against the same COBOL and suites and reported separately, never mixed into the frozen
counts. There are none yet.

Write them **without reading** `../programs/*/heldout_suite.json`, `expected.json`, `defects/` or
`defects.json`. Work from `program.cbl`, its copybooks and `reference.py`.

This folder adds defects to the frozen programs. For your own programs and cases, use a separate dataset
folder: [../EXTERNAL_DATASETS.md](../EXTERNAL_DATASETS.md).

For a program, for example `settlement`:

```
independent/settlement/defects.json
independent/settlement/my_defect_01.py
```

```json
[
  {"id": "settlement-IND-01", "file": "my_defect_01.py", "author": "<your name or role>",
   "category": "boundary", "description": "one sentence: what behaves differently"}
]
```

Each file is a copy of `reference.py` with one deliberate change. Ids must not repeat the frozen ids. A
malformed entry stops the evaluation before anything runs. Commit the files before the run, so the results
file's `commit` covers them.
