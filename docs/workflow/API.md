# Workflow parser, runner and API (Member 2)

The contract is [docs/v2/WORKFLOW_CONTRACT.md](../v2/WORKFLOW_CONTRACT.md) with
`backend/app/pipeline/workflow_contracts.py`. This page only adds what it leaves open.

| Piece | Where |
|---|---|
| Parser: `intake(files)` -> `PreparedWorkflow`, default inputs, problems | `backend/app/workflows/graph.py` |
| `WorkflowRunner`: `run_workflow(candidate, scenario, side, budget=...)` | `backend/app/workflows/execution.py` |
| Python submitted as plain modules -> `WorkflowCandidate` | `workflows/runner.py::candidate_of` |

## Project upload

COBOL, copybooks, `.jcl`, `manifest.json`, and `.txt`/`.dat` files inside a folder named `data`
(folder upload and Git import; z/OSMF import does not fetch JCL yet).

## manifest.json (Connect, `schema_version` "1")

Used as written and checked against the JCL: names, programs, datasets, `links` and `order` must
match, and `unresolved` must be empty. `datasets` with `role: "input"` are external; their `file` is
the default content. Optional extras, not yet agreed with Connect: `jobs[].max_rc` (becomes
`max_return_code`) and `jobs[].after` (a `declared` dependency). Without a manifest the order comes
from dataset use, marked `inferred`.

## Datasets in a program

Each step runs in its own container, in `/work`. Every bound file is there **under its DD name**, so
Python uses `open("CUSTIN")`, as the translation prompt says. `DD_<name>=/work/<name>` is also set,
which is how GnuCOBOL resolves `ASSIGN TO CUSTIN`. A `stdin` binding arrives on stdin; end with
`sys.exit(RETURN-CODE)`.

```python
with open("CUSTIN") as src, open("ACCTOUT", "w") as out:
    out.writelines(line for line in src if line[5:6] == "A")
```

`ASSIGN TO "CUSTIN"` (quoted) is rejected by `prepare`.

## Routes

`GET /api/projects/{id}/workflow` returns `supported`, `problems`, `graph`, `plan`,
`input_datasets`, `default_datasets`.

`POST /api/workflow-runs` (202: `id`, `status`, `candidate_sha256`)

```json
{ "project_id": 1, "side": "python", "datasets": {"DEMO.BANK.CUSTOMER": "..."},
  "modules": {"ACCTEXT": "...", "ACCTINT": "...", "ACCTRPT": "..."} }
```

- Exactly one of `modules`, `candidate` (a `WorkflowCandidate`, its plan and hashes are verified) or
  `candidate_run_id` (**preview**: exactly that run's candidate). `side: "cobol"` may omit all three.
- `datasets` replaces the project's data files.

`GET /api/workflow-runs/{id}`: `status` (`queued`, `running`, `completed`, `failed`,
`incomplete`), `progress`, `candidate`, `scenario`, `steps` (`StepResult`s as they finish),
`execution` (`WorkflowExecution`). `GET /api/projects/{id}/workflow-runs` lists them.

Errors (`detail.code`): `unsupported_workflow`, `invalid_candidate`, `candidate_not_found`,
`invalid_inputs`, `inputs_too_large`, `candidate_too_large`, `workflow_queue_full`.

Runs carry **no approval** and never read or change reviews. Docker results here are GnuCOBOL, not
z/OS; `execution_mode: "mock"` did not run in the sandbox. Only `status` is computed here; parity is
the intelligence side's.

Limits: 16 jobs, 50 steps, 12 programs; 20 million characters of output per run; 600 s budget.

## Demonstration sample

Connect's `extension/samples/bank-batch` (fetched by CI at a pinned commit). The Python versions in
`backend/tests/workflow_fixture.py` are **hand-written** test references, not AI output.
