# Workflow comparison, repair and review: what exists (at `76cd335`)

For Connect (Member 3) and Studio (Member 1). Both must call the same backend routes and must not compare,
judge or decide eligibility on the client.

| Capability | Engine logic | Public route | For workflow runs |
|---|---|---|---|
| Comparison | `compare_executions` | none | **PENDING** |
| Repair and judge | `workflow_repair.repair`, `judge` | none | **PENDING** |
| Accept / Reject | none for workflows | `/api/runs/...` only (single program) | **NOT SUPPORTED** |

The three functions are called only by tests (`backend/tests/test_workflow_*.py`). Neither Connect
(`cbb750b`) nor Studio calls any comparison, repair or review route for a workflow run.

## What a workflow run gives today

`POST /api/workflow-runs` (202), `POST /api/projects/{id}/workflow-modernizations` (202),
`GET /api/workflow-runs/{id}` (poll), `GET /api/projects/{id}/workflow-runs`.
Code: `backend/app/routers/workflows.py:149`, `:181`, `:268`.

- Run `status`: `queued`, `running`, `completed`, `failed`, `incomplete`. `stage`: `queued`, `translating`,
  `executing`, `finished`.
- Step `status`: `completed`, `abended`, `bypassed`, `not_executed`, `timeout`, `compile_error`, `infra_error`.
- **`completed` means the programs ran. It does not mean the Python matches the COBOL.** No response carries a
  parity verdict.
- One run is one side of one scenario. It always executes the whole workflow.

## 1. Comparison

`compare_executions(candidate, cobol, python) -> ScenarioParity`
(`backend/app/pipeline/workflow_parity.py:85`; types in `workflow_contracts.py`).

It requires the same `scenario_id`, the same `candidate_sha256` on both sides, every plan step reported once
and one execution mode. So the COBOL run must be started **with the Python candidate**:

```json
{"project_id": 1, "side": "cobol", "candidate_run_id": 7, "scenario_id": "fixture", "datasets": {"DEMO.BANK.CUSTOMER": "..."}}
```

A COBOL run started without `candidate_run_id` has the hash of a candidate with no modules and cannot be
compared. Connect's "run" action does this today (`extension/src/commands/jobs.ts`).

`compare_executions` does not check the datasets, only `scenario_id` (default `preview`). A route must also
require equal `scenario_sha256` and `snapshot_id`.

Values: `verdict` is `match`, `mismatch` or `inconclusive`. `differing` holds `status`, `return_code`,
`stdout`, `dataset:NAME`. `role` is `first_divergence`, `root_cause_candidate`, `propagated` or null.
`order_preserved` is true, false or null. `first_divergence` is a step id or null.

Recorded result (`evidence/workflow-bank-batch-repair-replay.json`, a seeded defect):

```json
{"scenario_id": "fixture", "verdict": "mismatch", "order_preserved": true,
 "steps": [
  {"step_id": "DLYEXTR.EXTRACT", "verdict": "match", "differing": [], "role": null},
  {"step_id": "DLYINT.INTEREST", "verdict": "mismatch", "differing": ["dataset:DEMO.BANK.POSTED"], "role": "first_divergence"},
  {"step_id": "DLYRPT.REPORT", "verdict": "mismatch", "differing": ["stdout"], "role": "propagated"}],
 "final_datasets": {"DEMO.BANK.ACTIVE": "match", "DEMO.BANK.POSTED": "mismatch"},
 "first_divergence": "DLYINT.INTEREST"}
```

It carries no candidate or scenario hash. Field-level values are not in it: show them from the two
executions' `outputs` and `stdout`.

## 2. Repair and judge

`repair(candidate, parity, cobol, python, inputs, *, gemini, budget)` (`workflow_repair.py:65`) asks Gemini for
a new version of **one** module, the program of `first_divergence`. It runs nothing and stores nothing. It
refuses when there is no divergence, when an earlier step is inconclusive, when the text is unchanged or when a
dataset binding is dropped.

`judge(step_id, before, after)` (`:89`) takes two lists of `ScenarioParity`:

```json
{"decision": "awaiting_review", "regressions": [], "target_still_differs": [], "all_scenarios_match": true}
```

- `decision` is `rejected` or `awaiting_review`. Neither is an approval.
- `rejected`: a scenario was not run again, a matching step no longer matches, the target step is not `match`
  (inconclusive included), or `after` is empty.
- `awaiting_review` is possible with `all_scenarios_match: false`: another step that already differed still does.
- It receives no hashes. The caller must make sure `after` belongs to the repaired candidate and to the same
  scenario data as `before`.

Re-verification: nothing re-runs automatically. The caller must run **both sides of every retained scenario**
for the repaired candidate (both, because parity requires one candidate hash). The backend does not store
which scenarios are retained. `tests/test_workflow_integration.py` performs this sequence in Docker with a
recorded Gemini response.

Lineage that exists: `POST /api/workflow-runs` with `candidate` (the repaired `WorkflowCandidate`) and
`parent_run_id` stores a new run; earlier runs are not changed. `parent_run_id` is only checked to be a run of
the same project. `repair_record` (`:107`) builds the before/after document but no route returns it.

## 3. Accept / Reject

**Workflow candidates cannot be accepted or rejected.** There is no table, route or status for it.
`candidate_run_id` only **selects** a candidate to run; it is not approval. Connect's Accept/Reject buttons act
on single-program runs.

### The single-program mechanism (`/api/runs`), for reference

Review: `POST /api/runs/{id}/reviews` (`routers/runs.py:596`), `GET` the same path, `GET /api/runs/{id}/evidence`.

```json
{"reviewer": "name", "decision": "approve", "comment": "",
 "expected_candidate_sha256": "<64 hex>", "expected_evidence_revision": "<trust.evidence_revision>"}
```

`201` returns the stored review: `id`, `run_id`, `reviewer`, `decision`, `comment`, `target`, `created_at`,
`candidate_sha256`, `suite_sha256`, `candidate_version`, `snapshot_id`, `evidence_revision`,
`verification_state`.

- `decision`: `approve`, `reject`, `needs_changes`.
- `approve` needs both `expected_` fields (422 if missing) and no `approval_blockers` (409). Blockers
  (`governance.py:53`): run not completed; any test mismatched or errored; not real Docker execution; evidence
  not sealed by this server or changed since; evidence for another candidate or suite; a required output file
  missing; a generated test showed different behaviour. Surviving mutants do not block.
- `reject` and `needs_changes` need no hash and no eligibility. **Send both hashes anyway**, or the decision can
  attach to a candidate newer than the one the user saw.
- Stale: the `GET .../evidence` field `acceptance.human_decision` becomes null when the candidate, suite or
  evidence changes. The review row stays in history. Show `acceptance.verified_acceptance`, not the last row.
- Errors on these routes are `{"detail": "text"}`.
- `reviewer` is free text: the shared token does not identify a person.

Candidate repair (selection, not approval), `routers/insights.py:174-200`:

| Route | Body |
|---|---|
| `POST /api/runs/{id}/repair-proposals` | `{"expected_candidate_sha256": "...", "background": true}` (201, or 202 then poll `GET`) |
| `POST .../{proposal_id}/apply` | `{"editor": "...", "expected_candidate_sha256": "...", "comment": ""}` |
| `POST .../{proposal_id}/reject` or `/cancel` | `{"editor": "..."}` |

Proposal `status`: `generating`, `proposed`, `failed`, `stale`, `applied`, `rejected`, `cancelled`.
`apply` makes the proposal the current candidate, clears the evidence, records `needs_changes` and queues
re-verification. A new `approve` is still required. Errors are `{"detail": {"code": "...", "message": "..."}}`.

## Smallest wrapper (proposal only, not implemented, needs Luzain's agreement)

1. **Comparison** (small, read-only, no database change):
   `GET /api/workflow-runs/{python_run_id}/parity?reference_run_id={cobol_run_id}`. Check finished, sides, equal
   candidate, scenario and snapshot; return `compare_executions` plus `candidate_sha256` and `scenario_sha256`.
   Connect must start the COBOL run with `candidate_run_id`.
2. **Repair** (larger): a POST that loads the divergent pair, calls `repair`, and stores the new candidate as a
   run with `parent_run_id`; then a GET that requires both sides of the same scenario hashes and returns
   `judge`. It calls Gemini.
3. **Accept / Reject** (needs a new table, so a database change): bind `candidate_sha256`, suite hash and
   evidence generation (`WorkflowEvidence` in `workflow_contracts.py` already names them), and define
   eligibility. Proposed: every retained scenario `match` in real Docker execution. Luzain decides this.
