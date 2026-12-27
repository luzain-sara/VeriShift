# Banking validation repository

Original code written for VeriShift (with Claude). No third-party source. The project has no licence file, so
no reuse rights are granted to anyone outside the team until the team chooses one.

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

To check the live Gemini translation instead, create a run without `python_source` (needs `GEMINI_API_KEY` and
`GEMINI_MODEL`). That has not been run for this repository.

Expected values come from running the COBOL; nothing in the Engine refers to these programs.
