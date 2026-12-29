# SAMPLE: a step skipped after a failed validation

Written for VeriShift. Not from a real bank or mainframe; the JCL has not run on one.

`VALJOB` has two steps. `VALIDATE` ends with return code 8 when an amount is not
numeric. `TOTAL` has `COND=(4,LT,VALIDATE)`, which **skips** it when 4 is less
than that code. In the workflow contract that is
`run_when = {"not_of": {"step": "VALJOB.VALIDATE", "relation": "gt", "value": 4}}`.

| Scenario (`scenarios.json`) | VALIDATE | TOTAL | DEMO.VAL.TOTAL |
|---|---|---|---|
| `validation-fails` | completed, RC 8 | **bypassed** | not created |
| `validation-passes` | completed, RC 0 | completed, RC 0 | `000000350` |
| `no-input` (no transaction file at all) | the original fails | bypassed | not created |

`no-input` differs from an empty file. The backend compares a translation with the
original's failure, and requires this case before acceptance.

Expected outputs are in `expected/`, from real GnuCOBOL 3.1.2 runs (the
`verishift-cobol` image) in which the skip was applied by a shell script.
