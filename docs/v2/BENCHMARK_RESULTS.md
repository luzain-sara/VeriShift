# VeriShift benchmark results

Behaviour is checked only on the listed test cases. Matching results do not prove equivalence.
**No real mainframe has been used.** Deployment and job results come from a simulated mainframe (stand-in).

## 1. Gemini translation of ACCTPOST, run 8 (real Docker)

Model for all three calls: `gemini-3.1-flash-lite` (the fallback; the configured primary is `gemini-3.8-flash`).

| Version | Who produced the Python | Result | Mutants killed |
|---|---|---|---|
| v1 `a553644e` | **Gemini translation**, unchanged | 0 of 2 match: count printed `1`, COBOL prints `0001` | not scored |
| v2 `22b35e42` | **Gemini repair 1** | 4 of 4 match (2 supplied, 2 generated); 16 of 17 with the sample suite: input rounded where COBOL truncates | 10 of 20 |
| v3 `8ae2a476` | **Gemini repair 2** | 16 of 17, not fixed. 16 of 18 after adding a half-cent fee case | not scored |
| v4 `ec040f68` | **Manual edit** by the validation agent, not Gemini | 18 of 18 match | 14 of 20 |

v4 was approved with the reviewer name `Phase 8A validation (automated)`. **That is not a human review.**
Evidence: [`evidence/acctpost-run8.export.json`](evidence/acctpost-run8.export.json),
[`evidence/acctpost-run8.versions.json`](evidence/acctpost-run8.versions.json).

## 2. Automatic targeted tests (real Docker, model stubbed out: no Gemini calls)

"Before" is the weak suite alone. "After" is the same candidate and suite with automatic generation.
A generated case is kept only if COBOL and Python agree on it and the targeted mutant differs.

| Fixture | Python | Cases | Mutants killed | Time |
|---|---|---|---|---|
| `samples/demo/tiers.cbl` | hand-written reference | 1 → 4 | 0 of 3 → **3 of 3** | 50 s |
| `samples/banking/INTPOST.cbl` | hand-written reference | 1 → 4 | 2 of 10 → **5 of 10** | 127 s |
| ACCTPOST, run 8's v4 candidate | Gemini, repaired, manually edited | 18 → 19 | 14 of 20 → **15 of 20** | 331 s |

## 3. Hand-written reference candidates, full suites

Recorded by Member 2 (CI, real Docker, commit `6decfb1`, before integration); not rerun. See
[`MAINFRAME_ROUNDTRIP.md`](MAINFRAME_ROUNDTRIP.md).

| | ACCTPOST | INTPOST |
|---|---|---|
| Cases matching | 18 of 18 | 12 of 12 |
| Mutants killed, before → after generation | 14/15 → 15/15 | 5/10 → 7/10 |
| Seeded defect | detected, deployment refused | detected, deployment refused |
| Deployment | stand-in only | stand-in only |

## 4. Simulated mainframe (combined product)

Member read, upload of the approved v4 candidate, identical USS read-back, refusal of a path outside the root
and job submission worked. The job reported `mismatch`, as expected: the stand-in runs nothing and returns
fixed text. It is not evidence about z/OS behaviour.

## Limitations

- Only ACCTPOST has been translated by Gemini in the combined product. INTPOST has not.
- Gemini's first translation had a defect, and two repairs did not remove all of them.
- With a large suite the targeted search stops early to keep executions for re-verification
  (limit 500 per run). The run reports this in its limitations.
- "Generate targeted tests" in the web app proposes tests only for single-paragraph, single-record programs.
  Automatic generation during a run also covers the fixtures above.
- Surviving mutants remain for INTPOST and ACCTPOST.
