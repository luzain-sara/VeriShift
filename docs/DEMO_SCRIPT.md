> Release update: Phase 13 reproduced real Docker infrastructure tests and inspected
> existing production run 4. Earlier UNCONFIRMED lines below are historical rehearsal
> guidance, not the current evidence status. Use the read-only route below for the
> release demonstration; do not create a new Gemini run without authorization.

## Read-only production demonstration (release candidate)

1. Start the backend and frontend using the root README; Docker must be reachable.
2. Open `http://127.0.0.1:5173/#/` and show real run history. Use example data only
   to populate the local form; do not click Create Run during a quota-free demo.
3. Open `#/runs/4` for source/candidate comparison and actual verification gaps.
4. Open `#/runs/4/evidence`: 10/10 executed matches, 33.3% mutation score (2/6 killed),
   zero generated tests and 2/6 usable Python mappings. Explain surviving mutations.
5. Export Evidence to inspect the stored record. Show Accept/Edit/Reject controls,
   but do not submit decisions or edit this production candidate.
6. Open `#/runs/3/evidence` to show a failed run and unavailable verification evidence.
7. Keep the separate historical 0/6 to 4/6 strengthening replay and independent
   benchmark distinct: the independent benchmark reproduced 2/6 to 4/6 detections (+33.33
   percentage points) under its declared RESULT-record policy. See `docs/RELEASE_QA.md`.

---

# VeriShift demo script

Two paths, about 5 minutes each. **Path A** needs no Docker or Gemini. **Path B** needs both.

**[UNCONFIRMED]** marks a claim that needs real Docker or Gemini. Don't say it as fact until someone on the team has
seen it happen on the demo machine. Until then, say the "if unconfirmed" line.

---

## Path A: sample page only

**Before:** start the frontend (`cd frontend && npm run dev`) and open `http://localhost:5173/#/sample`.
The header shows "API unreachable" if the backend is off. That is fine for this path.

| Time | Click | Say |
|---|---|---|
| 0:00 | Stay at the top and point at the orange banner. | "Everything on this page is sample data, made up to show the screens. No program was run to produce it." |
| 0:30 | Point at the two code panels. | "On the left is a small COBOL interest program. On the right is a Python version. The hard question isn't writing the Python. It's knowing whether it behaves the same." |
| 1:10 | Scroll to **Business rules (sample)**. | "Each rule points to the COBOL lines it comes from, so a reviewer can check it against the source." |
| 1:40 | Scroll to **Differential verification**. Point at 3 cases, 2 matched, 1 mismatched. | "VeriShift is designed to run both programs on the same inputs and compare the outputs exactly. In this sample, two cases match and one doesn't." |
| 2:15 | Point at the red TC3 row. | "COBOL prints minus 0.00 and Python prints 0.00. It looks trivial, but a system reading that output could break. We show it instead of hiding it." |
| 2:50 | Scroll to **Mutation testing**. Point at 3 mutants, 1 killed, 2 survived. | "Next we ask whether the tests are any good. We make small deliberate mistakes in copies of the Python. If the tests still pass, they have a gap. Here, two mistakes got through." |
| 3:35 | Point at **Targeted generated tests**, row GT1. | "So a new test is aimed at the gap. This one uses a balance of exactly zero, to tell 'greater than' from 'greater than or equal'." |
| 4:10 | Scroll to the bottom banner. | "Again, these are sample numbers. In the app, a person makes the final decision. The tool only gathers evidence." |
| 4:35 | Stop here and take questions. | "The screens are built and tested. What is still open is a confirmed end-to-end run with real Docker and real Gemini." |

---

## Path B: live

**Use this path only if all of these are true:**
- [ ] The header says **Docker sandbox available**.
- [ ] The backend was started with `GEMINI_MODEL` and `GEMINI_API_KEY` set, and its log doesn't say "pipeline disabled".
- [ ] You have done one full rehearsal on this machine, and that run finished.
- [ ] You have `samples/loan_processing.cob` from Vaishnavi's branch (`member2/loan-processing-evaluation`).

**Before:** leave the rehearsal run in the list. A run may take up to 10 minutes, so you will start a new one and then
show the finished one. Creating a run uses Gemini requests.

| Time | Click | Say |
|---|---|---|
| 0:00 | Open `http://localhost:5173`. Point at the Docker badge. | "The backend reports that Docker is available. Programs are meant to run in isolated containers, never directly on this computer." **[UNCONFIRMED]** |
| 0:25 | Type a name. **Choose File**, then pick `loan_processing.cob`. | "This is a COBOL loan program. It reads loan records and prints interest, penalty and total." |
| 0:50 | Click **Use example records (sample data)**. | "These three records are invented sample data, and they're labelled that way. Each line becomes its own test case." |
| 1:15 | Click **Create run**. Point at the stage name. | "Gemini is now asked to translate the COBOL and list its business rules." **[UNCONFIRMED]** |
| 1:45 | Scroll down to the greyed-out **Add case** button, then back up. | "Test cases are locked during a run, so nobody can change the evidence halfway through." |
| 2:05 | Click **VeriShift** in the header, then open the rehearsal run. | "That takes a while, so here is one that finished earlier." |
| 2:20 | Read the result banner aloud, exactly as written. | "This is what the tool found." Don't soften it if cases differ. **[UNCONFIRMED]** |
| 2:45 | Open the **verification** tab. Point at the badge. | Badge says DOCKER: "These outputs came from the sandbox." **[UNCONFIRMED]** Badge says MOCK: "These are mock results. No real program was executed." |
| 3:15 | Open the **mutation** tab. | Read the real numbers. "Each survivor is a gap in the tests, not proof of a bug." If there is no report: "Test strength is only measured when all outputs match." **[UNCONFIRMED]** |
| 3:50 | Open **evidence & review**. Point at **Limitations**. | "The tool lists what it could not establish." |
| 4:15 | Point at **Accept** without clicking. | "Accept only works with current evidence for this exact code, and a person has to click it. For mock evidence the button says 'Accept mock result'." |
| 4:40 | Stop here and take questions. | "It gathers evidence. A person decides." |

**If something fails:** read the failure message aloud, say "this is how the tool reports a failure", and switch to Path A.

**If unconfirmed**, say this in place of any marked line:
> "This step is designed to use real Docker and Gemini. We haven't confirmed that end to end yet."

---

## Questions to expect

**Did this run on real Docker?**
- Path A: "No. That page is made-up sample data."
- Path B, not confirmed: "The sandbox's own tests run on real Docker. All 13 passed on Ubuntu in GitHub Actions.
  We haven't confirmed a full end-to-end run of the app, and we haven't tested WSL 2."
- Path B, confirmed: "Yes, this run did." Say this only if the badge says DOCKER **and** the team has confirmed the run.

**Does passing prove the code is equivalent?**
"No. It shows the outputs matched on the inputs we tried. Mutation testing helps us find weak tests, but untested inputs
could still behave differently. That's why a person reviews it."

**Did Gemini really write this Python?**
- Path A: "No, it's a sample."
- Path B: "That's what the live path is designed to do." **[UNCONFIRMED]** for the run you are showing.

**Does it work on any COBOL program?**
"Not yet. The pipeline supports one loan record format: ID, balance, rate and days."

---

## Confirm before removing any [UNCONFIRMED] mark

| Claim | Confirmed by | Date |
|---|---|---|
| The sandbox's nine tests ran on real Docker: 9 passed on Windows; 7 passed, 2 failed on Ubuntu under WSL 2 (before the access-list fix) | Luzain, in `docs/PHASE_8A_COMPLETION.md` | Committed 2026-12-12 |
| The sandbox's 13 real-Docker tests passed on Ubuntu 24.04 with none skipped (GitHub Actions run 49076376240, commit 13dec8c) | `.github/workflows/sandbox-real-docker.yml` | 2026-12-13 |
| The sandbox passes on Ubuntu under WSL 2 after the fix | | |
| COBOL and Python ran in real Docker through the combined app | | |
| Gemini translated the COBOL in a run created from the UI | | |
| One full run finished on the demo machine | | |

The sandbox rows cover the sandbox on its own, not the app end to end, so they don't clear any mark. On Linux,
including WSL 2, the backend needs the `acl` package (`sudo apt-get install -y acl`); without it every run reports
infra_error. The repository's notes also report one
successful Gemini translation, but its output was never executed. Neither is a full run of the combined app.
