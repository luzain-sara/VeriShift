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
| 10 | `GET /api/workflow-runs/{run}/review`, then `POST …/reviews` | a person accepts or rejects |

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
 "review_eligible": false, "approval_supported": true, "human_decision": null}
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

## Accept, Edit, Reject

`run_id` is any run that holds the candidate. A decision is about `candidate_sha256` on that run's snapshot.
It is a local record: nothing is deployed and nothing is written to the mainframe. `review_eligible` in the
judgement is **not** acceptance eligibility; only `eligible` below is, and the server computes it from stored runs.

### `GET /api/workflow-runs/{run_id}/review`

```json
{"run_id": 1, "project_id": 1, "snapshot_id": 1, "candidate_sha256": "ccc03818…",
 "eligible": false, "evidence_revision": "8d761125…", "human_decision": null,
 "blockers": [{"code": "not_verified", "scenario_id": "large", "input_sha256": "a8e1efc7…"}],
 "required_scenarios": [
  {"scenario_id": "preview", "input_sha256": "61d4a990…", "sources": ["snapshot_data", "run"],
   "datasets": {"DEMO.IN": "010\n020\n"}, "python_run_id": 1, "cobol_run_id": 2, "verdict": "match"},
  {"scenario_id": "large", "input_sha256": "a8e1efc7…", "sources": ["run"],
   "datasets": {"DEMO.IN": "040\n050\n"}, "python_run_id": null, "cobol_run_id": null, "verdict": null}],
 "reviews": []}
```

**Required scenarios** (the client cannot shorten this list): the snapshot's own data files; every entry of a
root `scenarios.json` (`[{"id": "…", "datasets": {"DSN": "text"}}]`; a non-list or a dataset the workflow does
not read blocks acceptance) in the snapshot; and every input ever run in this project that supplies the
workflow's datasets, on either side, by any candidate and from any snapshot. They are told apart by input
content, not by id. A dataset added since that run is filled from the snapshot's data. If it cannot be, or the
run used a name the workflow no longer reads in place of one it now reads (a rename), acceptance is blocked
with `earlier_input_not_covered` (`run_id`, `scenario_id`). There is no waiver yet. An input on which the original COBOL fails therefore keeps blocking; there is no way yet
to mark an input invalid. For each, the newest Python run of this candidate and the newest COBOL run with the
same `scenario_id` and data must match.

Blocker codes: `not_verified` (no run of this candidate), `no_original_run` (no COBOL run with that
`scenario_id`), `execution_not_completed` (queued, running, failed, timed out, abended or infrastructure
error), `mismatch`, `inconclusive`, `not_real_execution` (not Docker), `no_scenarios`, `scenarios_unreadable`,
`earlier_input_not_covered`.
There is no mismatch classification, so every mismatch blocks. No challenge or mutation check is required by
policy or run for workflows.

**Limit:** the server cannot know an input that nobody declared or ran. With no `scenarios.json` and only the
project's data file, acceptance rests on that one input. Show `required_scenarios` to the reviewer.

### `POST /api/workflow-runs/{run_id}/reviews` (201)

```json
{"reviewer": "name", "decision": "approve", "comment": "",
 "expected_candidate_sha256": "ccc03818…", "expected_evidence_revision": "0667bbd6…"}
```

`decision` is `approve` (the Accept button) or `reject`. `approve` requires `expected_evidence_revision` and an
eligible candidate. `reject` needs no eligibility. Response:

```json
{"id": 1, "project_id": 1, "run_id": 1, "snapshot_id": 1, "candidate_sha256": "ccc03818…",
 "reviewer": "name", "decision": "approve", "comment": "", "evidence_revision": "0667bbd6…",
 "evidence": [{"scenario_id": "preview", "input_sha256": "61d4a990…", "python_run_id": 1, "cobol_run_id": 2,
               "verdict": "match"}],
 "created_at": "2026-12-29T02:12:07+00:00"}
```

Errors: 404 `workflow_run_not_found`; 409 `candidate_not_ready`, `incompatible_runs`, `stale_candidate`,
`stale_evidence`, `not_eligible` (with `blockers`); 422 `evidence_revision_required`.

`human_decision` shows the latest decision. An acceptance reads as null as soon as any evidence changes: a new
run of a required scenario, even a matching one, or a new input. Accept again after reading the new state.
Every decision stays in `reviews`; the table refuses updates and deletes.

### `POST /api/workflow-runs/{run_id}/edit` (201)

```json
{"editor": "name", "modules": {"TOTAL": "<new Python source>"}, "comment": "",
 "expected_candidate_sha256": "ccc03818…"}
```
```json
{"id": 4, "parent_run_id": 1, "status": "queued", "changed_programs": ["TOTAL"],
 "previous_candidate_sha256": "ccc03818…", "candidate_sha256": "ff5534c5…"}
```

The edit is a new candidate in a child run; the original is unchanged and the edit is recorded in its history.
The new candidate has no verification: run it on every required scenario before it can be accepted.

Errors: 409 `candidate_not_ready`, `stale_candidate`, `no_change`; 413 `candidate_too_large`;
422 `invalid_candidate`; 429 `workflow_queue_full`.

`reviewer` and `editor` are free text: the shared token does not identify a person.

## Integration

- **Studio and Connect:** enable Accept only when `eligible` is true; send back the two hashes exactly as read;
  on any 409 reload `review`. Do not keep an approval state of your own.
- **Connect:** upload `scenarios.json` with the project when it exists, so its inputs are required. Its
  "preview modernized" action picks the newest run with a candidate, which may be unaccepted or rejected;
  show `human_decision` beside it. Its existing Accept/Reject buttons are for single programs.

## Missing-input scenarios (additive)

Three input states: with records, empty (`"datasets": {"DEMO.VAL.TXN": ""}`), **absent** (no file at all). Both fields
take **dataset names** (`DEMO.VAL.TXN`), never DD names (`TXNIN`). An absent input is never replaced by uploaded
default data. Only external, non-stdin inputs can be absent.

`POST /api/workflow-runs`, original first, then the candidate:

```json
{"project_id": 7, "side": "cobol", "scenario_id": "no-input", "absent_datasets": ["DEMO.VAL.TXN"]}
{"project_id": 7, "side": "python", "scenario_id": "no-input", "absent_datasets": ["DEMO.VAL.TXN"], "candidate_run_id": 41}
```

Use the same `scenario_id` and inputs on both sides: that is how the two runs are paired. The candidate is identified by
`candidate_run_id` (or `modules`); decisions still send `expected_candidate_sha256` and `expected_evidence_revision`.

Root `scenarios.json` declaration:

```json
[{"id": "no-input", "datasets": {}, "absent": ["DEMO.VAL.TXN"]}]
```

422 `invalid_inputs`: a name in `absent_datasets` that is unknown, not external, stdin-bound or also in `datasets`.
A declaration with any of those faults blocks review as `scenarios_unreadable`. `scenario.absent` appears on such runs,
`required_scenarios[].absent` in the review state.

Required: declared scenarios, earlier runs of the candidate's project, and for conditional-batch (program `TXNVAL`,
DD `TXNIN`) the absent `TXNIN` scenario even if nothing declares it. Other applications are not required to test it.

### Comparison and blockers

For absent scenarios only, the original's crash is compared instead of being `inconclusive`. `match` needs equal step
statuses (including `abended` and `bypassed`), return codes, stdout, output presence and content, and execution order.
**stderr is not compared.** A match is observable equivalence in the tested GnuCOBOL environment, not proof of the same
internal cause and not z/OS semantics. Normal-input comparison is unchanged. `GET .../parity` and repair use the same rule;
repair evidence then adds `absent_inputs` (DD names) and the observed `status` and `stderr`.

| Blocker | Meaning |
|---|---|
| `not_verified` / `no_original_run` | the Python / COBOL side has not run |
| `missing_input_discrepancy` | observable behaviour differs |
| `missing_input_unproven` | timeout, compile error, truncated output, or a step left `not_executed` |
| `execution_not_completed` | a run is unfinished or hit an infrastructure error |

A step `not_executed` after a crash (a dependent **job**, as opposed to a later step of the same job, which is
`bypassed`) stays unproven, so such an application cannot be accepted on that scenario. No waiver exists. Edits and
repairs make a new candidate, which must run every required scenario again.
