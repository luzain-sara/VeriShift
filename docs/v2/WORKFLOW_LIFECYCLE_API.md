# Workflow modernization, verification, repair and review API

For Connect (Member 3) and Studio (Member 1). Both use these routes and do not compare, judge or decide
eligibility on the client. Schemas: `docs/openapi.json`. Errors: `{"detail": {"code": "...", "message": "..."}}`.
Authentication: `Authorization: Bearer <VERISHIFT_API_TOKEN>` when the server sets it, else loopback only.

Code: routes `backend/app/routers/workflows.py`, orchestration `backend/app/workflows/lifecycle.py`, verdicts
`backend/app/pipeline/workflow_parity.py` and `workflow_repair.py` (unchanged).

## Sequence

| # | Call | Result |
|---|---|---|
| 1 | `POST /api/projects`, `POST /api/projects/{id}/import` (or `/import-zosmf`) | snapshot |
| 2 | `GET /api/projects/{id}/workflow` | jobs, order, datasets, or why it cannot run |
| 3 | `POST /api/projects/{id}/workflow-modernizations` | Python candidate + its first run (calls Gemini) |
| 4 | `POST /api/workflow-runs`, `side: "cobol"`, per scenario | original behaviour |
| 5 | `POST /api/workflow-runs`, `side: "python"`, `candidate_run_id`, per scenario | candidate behaviour |
| 6 | `GET /api/workflow-runs/{python}/parity?reference_run_id={cobol}` | comparison |
| 7 | `POST /api/workflow-runs/{python}/repair` | revised candidate as a child run (calls Gemini) |
| 8 | step 5 again with `candidate_run_id` = the child, **for every scenario** | re-verification |
| 9 | `GET /api/workflow-runs/{child}/judgement` | decision over all scenarios |

Steps 4 and 5 are asynchronous (202): poll `GET /api/workflow-runs/{id}` until `status` is `completed`,
`failed` or `incomplete`. **`completed` means the programs ran, not that they match.** Use the same
`scenario_id` and `datasets` on both sides.

```json
{"project_id": 1, "side": "cobol", "scenario_id": "large", "datasets": {"DEMO.IN": "040\n050\n"}}
{"project_id": 1, "side": "python", "candidate_run_id": 3, "scenario_id": "large", "datasets": {"DEMO.IN": "040\n050\n"}}
```

A COBOL run serves every candidate of the same snapshot, plan and scenario, so it is not repeated after a
repair, and it may be started without `candidate_run_id` (as Connect does).

## Comparison: `GET /api/workflow-runs/{run_id}/parity?reference_run_id=N`

`run_id` is a Python run and `N` a COBOL run, both finished, in one project. Refused (`incompatible_runs`,
with `differing`) unless `snapshot_id`, `scenario_sha256`, `plan_sha256` and the COBOL sources are equal.
Read-only; nothing is stored. Response (from a controlled test, hashes shortened):

```json
{"run_id": 1, "reference_run_id": 2, "project_id": 1, "snapshot_id": 1,
 "scenario_id": "large", "scenario_sha256": "1b6f0c47…", "plan_sha256": "ceae659b…",
 "candidate_sha256": "417369d4…", "reference_candidate_sha256": "dead5ab5…", "execution_mode": "mock",
 "verdict": "mismatch", "order_preserved": true, "first_divergence": "TOTAL.RUN",
 "steps": [
  {"step_id": "TOTAL.RUN", "verdict": "mismatch", "differing": ["stdout", "dataset:DEMO.OUT"],
   "role": "first_divergence",
   "reference": {"status": "completed", "return_code": 0},
   "candidate": {"status": "completed", "return_code": 0}}],
 "final_datasets": {"DEMO.MID": "match", "DEMO.OUT": "mismatch"}}
```

`verdict`: `match`, `mismatch`, `inconclusive`. `role`: `first_divergence`, `root_cause_candidate`,
`propagated` or null. Contents of outputs are in the two runs (`execution.steps[].outputs`, `stdout`).

Errors: 404 `workflow_run_not_found`; 409 `run_not_ready`, `candidate_not_ready`, `incompatible_runs`;
422 `invalid_reference`.

## Repair: `POST /api/workflow-runs/{run_id}/repair`

```json
{"reference_run_id": 2, "expected_candidate_sha256": "417369d4…"}
```

Synchronous. Repairs the one module of the first divergent step, stores the new candidate as a Python run
with `parent_run_id = run_id`, queues it for that scenario and answers `201`:

```json
{"id": 3, "parent_run_id": 1, "reference_run_id": 2, "status": "queued",
 "step_id": "TOTAL.RUN", "program": "TOTAL", "reason": "scripted",
 "previous_candidate_sha256": "417369d4…", "candidate_sha256": "ccc03818…",
 "evidence": {"scenario": "large", "step": "TOTAL.RUN", "differs_in": ["stdout", "dataset:DEMO.OUT"],
   "inputs": {"NUMIN": "040\n050\n"},
   "expected": {"return_code": 0, "stdout": "TOTAL 00090\n", "outputs": {"NUMOUT": "00090\n"}},
   "actual": {"return_code": 0, "stdout": "TOTAL 00050\n", "stderr": "", "outputs": {"NUMOUT": "00050\n"}},
   "jcl": [{"path": "jcl/TOTAL.jcl", "start_line": 3, "end_line": 3}], "downstream_affected": []},
 "ai_calls": [{"operation": "repair", "requested_model": "scripted", "outcome": "ok"}]}
```

Other modules and the earlier run are unchanged. `ai_calls` is also stored on the child run, and `reason`
as the module's explanation. The `evidence` object is returned but not stored.

Errors: 409 `stale_candidate`, `not_repairable` (no divergence, or an earlier step is inconclusive),
`repair_in_progress`, `attempts_exhausted` (`VERISHIFT_MAX_REPAIRS` stored repairs per candidate; a failed
model call stores nothing and is not counted), and the comparison errors; 422 `budget_exceeded`;
429 `workflow_queue_full`; 502 `gemini_failed`, `invalid_proposal`, `repair_failed`; 503 `gemini_unavailable`.

## Judgement: `GET /api/workflow-runs/{run_id}/judgement`

`run_id` is a finished run of the repaired candidate. The server, not the caller, picks the data: every
scenario run for any earlier candidate of the lineage, and the **newest** run of each kind.

```json
{"run_id": 3, "parent_run_id": 1, "candidate_sha256": "ccc03818…", "parent_candidate_sha256": "417369d4…",
 "suite_sha256": "4847018f…", "changed_programs": ["TOTAL"], "target_steps": ["TOTAL.RUN"],
 "decision": "awaiting_review", "regressions": [], "target_still_differs": [], "all_scenarios_match": true,
 "unresolved": [],
 "scenarios": [{"scenario_id": "large", "scenario_sha256": "1b6f0c47…",
   "before": {"run_id": 1, "reference_run_id": 2, "verdict": "mismatch", "first_divergence": "TOTAL.RUN"},
   "after": {"run_id": 3, "reference_run_id": 2, "verdict": "match", "first_divergence": null}}],
 "missing": [], "execution_mode": "mock",
 "review_eligible": false, "approval_supported": false, "human_decision": null}
```

- `decision`: `incomplete` (see `missing`: scenario, `before`/`after`, `cobol`/`python`), `rejected`
  (a match was lost or the target step does not match) or `awaiting_review`.
- **`awaiting_review` is not success.** Check `all_scenarios_match` and `unresolved`.
- `review_eligible` is true only for `awaiting_review`, all scenarios matching, in real Docker execution.
- A modernization runs the scenario `preview` on the Python side, so `preview` is retained: it needs a COBOL
  run and a run of the repaired candidate, or the decision stays `incomplete`.
- The retained set is what has actually been run. A scenario never run for an earlier candidate is unknown
  to the server, so one matching scenario is weak evidence.

Errors: 409 `no_parent_candidate`, `no_repair_target` (a manual edit that does not change a divergent
module), and the comparison errors.

## Human review: not formal approval

| Term | For workflows |
|---|---|
| Candidate selection | `candidate_run_id`: which candidate to run |
| Candidate preview | a Python run and its outputs |
| Verification success | parity `match` on every retained scenario, real Docker execution |
| Human review | a person reading the judgement; **nothing records it** |
| Formal approval | **NOT SUPPORTED** for workflows |

There is no workflow Accept or Reject. `POST /api/runs/{id}/reviews` approves single programs only. Clients
must not store or display their own approval. A later approval route needs a table and an agreed rule
(Luzain): bind `candidate_sha256`, `suite_sha256` and the run ids that the judgement lists.

**Connect note:** its "preview modernized" action picks the newest run that has a candidate, which after a
repair is the repaired one even while it is unverified or rejected. Show the judgement beside it.
