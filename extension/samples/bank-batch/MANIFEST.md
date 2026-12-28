# manifest.json, version 1 (proposed, not yet agreed with the backend)

Written by Connect. All paths are relative to the manifest and use `/`.

| Field | Meaning |
|---|---|
| `schema_version` | `"1"` |
| `origin` | Where the files were read from; free text |
| `extracted_at` | ISO 8601 time |
| `dependency_basis` | How the order was found |
| `jobs[].name`, `order`, `jcl` | Job name, position from 1, JCL file |
| `jobs[].steps[]` | `name`, `program` or `procedure` (the other is null) |
| `jobs[].steps[].dd[]` | `name` (DD name), `dataset` (null for SYSOUT and the like), `disp` |
| `jobs[].programs[]` | `name`, `status` (`found`, `missing`, `utility`), `source`, `copybooks[]` |
| `links[]` | `from` job writes `dataset`, `to` job reads it |
| `datasets[]` | `name`, `role` (`input`, `intermediate`, `output`), `file` or null |
| `unresolved[]` | Text. **If this is not empty, `order` may be a guess: check before running.** |

## How the sample runs

A DD name is the name in `SELECT ... ASSIGN TO`. With GnuCOBOL, set `DD_<name>` to the file.

| Job | Program | Reads | Writes | Expected |
|---|---|---|---|---|
| DLYEXTR | ACCTEXT | `CUSTIN` = DEMO.BANK.CUSTOMER | `ACCTOUT` = DEMO.BANK.ACTIVE | `expected/DEMO.BANK.ACTIVE.txt` |
| DLYINT | ACCTINT | `ACCTIN` = DEMO.BANK.ACTIVE | `POSTOUT` = DEMO.BANK.POSTED | `expected/DEMO.BANK.POSTED.txt` |
| DLYRPT | ACCTRPT | `POSTIN` = DEMO.BANK.POSTED | SYSOUT | `expected/DLYRPT.sysout.txt` |

Records are 15 characters: id `9(5)`, status `X`, balance `9(7)V99` (no decimal point), one per line.

The expected files were produced by running the COBOL with GnuCOBOL 3.1.2 (the
`verishift-cobol` image) and 3.2 (Windows). Compare with LF line endings.

## JCL used

`JOB`, `EXEC PGM=`, `DD DSN=` with `DISP=SHR` or `DISP=(NEW,CATLG)`, `DD SYSOUT=*`.
One step per job. No `COND`, `IF`, procedures, symbols, `INCLUDE` or in-stream data,
so the sample does **not** exercise conditional execution.
