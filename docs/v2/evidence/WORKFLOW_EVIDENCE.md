# Workflow evidence: what each file is

Fixture: Connect's `bank-batch` (`7a94b1d`). All execution was GnuCOBOL and Python in Docker, not z/OS.
No result here was approved by a person.

| File | Model output | Execution |
|---|---|---|
| `workflow-gemini-responses.jsonl` | **Original live responses**: three translations, one line-reference correction, one repair | none |
| `workflow-bank-batch-repair-original.json` | **Original live** translation (one call in that run, two reused) and **original live** repair | that run, on Member 2's earlier runner (`87863d7`) |
| `workflow-bank-batch-live.json` | translations **reused** from the live responses; no new call | fresh, on runner `9cb879f` |
| `workflow-bank-batch-repair-replay.json` | **recorded** repair response **replayed**; no new call | fresh, on runner `9cb879f` |
| `workflow-bank-batch-assurance.json` | translations reused; no model call | fresh; four retained scenarios, extended operators (**headline score**) |
| `workflow-bank-batch-assurance-fixture-only.json` | translations reused; no model call | fresh; fixture input only, to show a boundary test killing a mutant |
| `workflow-bank-batch-defect-short-record.json` | translations reused, unmodified | fresh; **unseeded** defect, not repaired |

- The requested model was `gemini-3.8-flash`. Which model actually answered was not recorded.
- **Open defect:** for an active record shorter than 13 characters COBOL keeps it and the translated `ACCTEXT`
  drops it. The input is malformed for the 15-character layout: the balance field is partly spaces, so the
  COBOL figure for it (3270.57) is not meaningful business output. Whether to match it, reject such records or
  leave them out of scope is a team decision.
- The repair fixes a **seeded** defect (`<=` changed to `<` in `ACCTINT` by the test script).
- The first `ACCTRPT` translations were refused for listing `FUNCTION TRIM` as unsupported; the prompt was then
  clarified. The responses file holds only the accepted translation.
- **Hand-written Python, never AI output:** `test_workflow_docker.py`, `test_workflow_assurance.py`, and the
  `FILTER`/`TOTAL` modules in Member 2's `workflow_fixture.py`. The parity and repair unit tests use
  scripted model answers and hand-written execution records.
- Mutants are deliberate changes used to judge the tests. A surviving mutant is not a defect and is not repaired.
