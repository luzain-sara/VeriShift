# Banking validation repository

**Provenance:** the COBOL, copybooks, suites and `candidates/` were written for VeriShift by Claude at the
team's request (first committed in `1d9bc95`). Nothing was copied from an external repository.
**Licence (owner decision):** the project has no licence file, so no reuse rights are granted outside the
team. Choosing one for the sample or the project is the repository owner's call.

| File | Content |
|---|---|
| `ACCTPOST.cbl` | deposits, withdrawals with a rounded fee, transfers, insufficient funds, running balance |
| `INTPOST.cbl` | daily-rate interest with rounding and a running total |
| `copybooks/` | records and limits; `BANK-LIMITS` is shared by both programs |
| `suites/` | 17 and 10 boundary and negative cases |
| `candidates/` | hand-written Python candidates, **not** produced by the Engine's Gemini translation |

The programs share copybooks but do not `CALL` each other: the Engine compiles one source file per module.

## Reproduce

Needs Docker, Node 22.11+, Python 3.11. No Gemini key and no mainframe.

```sh
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt -r backend/requirements-core.txt
(cd zowe-adapter && npm ci --ignore-scripts)
sh sandbox/build.sh                                 # Windows: the two docker build commands in it
python tools/banking_validation.py --stand-in --report banking-report.json
```

Add `--gemini` (needs `GEMINI_API_KEY` and `GEMINI_MODEL` in the environment) to have the Engine translate
both programs, verify them and attempt one repair if needed. Generated files go to `banking-generated/`,
apart from the reference `candidates/`. **This has not been run yet.**

Results for the reference candidates: see "Validation status" in `docs/v2/MAINFRAME_ROUNDTRIP.md`.

Expected values come from running the COBOL; nothing in the Engine refers to these programs.
