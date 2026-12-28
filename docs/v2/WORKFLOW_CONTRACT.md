# Workflow contract, version 1

Types: `backend/app/pipeline/workflow_contracts.py`. Example graph: `samples/workflow/banking/workflow.graph.json`
(its JCL, COBOL and `scenarios.json` are beside it). Changes need all three owners.

## Flow

```
Zowe snapshot {path: text}            Member 3
  -> WorkflowGraph                    Member 2 (JCL parser)
  -> prepare(graph, files)            intelligence: checks, resolved COBOL, WorkflowPlan. No model call.
  -> translate_workflow(...)          intelligence: WorkflowCandidate
  -> WorkflowRunner(candidate, scenario, "cobol" | "python")   Member 2: WorkflowExecution
  -> compare_executions(candidate, cobol, python)               intelligence: ScenarioParity
  -> Studio (Luzain), Connect (Member 3)
```

`prepare` and `translate_workflow` are in `backend/app/pipeline/workflow.py`.

## Member 2: parser

Produce `WorkflowGraph`.

- Step ids are `JOBNAME.STEPNAME`. Every job, step and binding carries its JCL file and line.
- `source_path` is the program's COBOL file in the snapshot, or `null`. A `null` step is rejected.
- Binding modes: `in` (SHR, OLD read), `out` (NEW), `mod` (MOD), `inout`, `stdin` (SYSIN read by ACCEPT),
  `sysout` (no dataset). Leave out STEPLIB and other DDs the program never opens.
- Temporary datasets need unique names (`JOB1.&&TEMP`). `DD *` text goes in `Dataset.content`.
- **`COND=` says when to bypass, `run_when` says when to run, so negate it.** `COND=(4,GT,POST)` is
  `{"not_of": {"step": "POSTJOB.POST", "relation": "lt", "value": 4}}`. `COND=` without a step name
  expands to all earlier steps of the job. `EVEN` and `ONLY` go in `after_abend`.
- A test on a step that did not run is false. Use `evaluate_condition`, do not re-implement it.
- JCL does not order jobs. Mark an order you derived from dataset use as `"inferred": true`. A job that reads
  another job's dataset must depend on it, directly or through other jobs.
- List anything you cannot represent (PROCs, symbolic parameters, concatenation, GDG, utilities) in
  `unsupported`. A non-empty list is rejected.

## Member 2: runner

Implemented by `run_workflow` in `backend/app/workflows/execution.py` (Member 2's branch). The runner
binds each dataset to the environment variable `DD_<name>`; translated Python opens
`os.environ.get("DD_<name>", "<name>")`. For each step, in `plan.steps` order:

1. Apply job dependencies with `dependency_satisfied`, then `run_when` and `after_abend`. JCL states no
   order or gate between jobs, so that function is VeriShift policy: the earlier job did not abend or stop,
   and its highest return code is within `max_return_code` when a source states one.
2. Build an `ExecuteRequest`. COBOL source: `ProgramSource.cobol_source`. Python source:
   `ProgramModule.python_source` (script or existing bundle).
3. Initial datasets are `plan.datasets[].content`, replaced by `scenario.datasets`. An external dataset
   with neither is an error, not empty input. `TestCase.files`: `{dd: content}` for `in`, `inout` and `mod` bindings. `stdin`: the `stdin` binding's content.
   `output_files`: the DD names of `out`, `mod` and `inout` bindings.
4. Status and return code come from `step_status(result)`. A non-zero exit is normally a return code, not a
   failure.
5. Store each output under its dataset name for later steps. A missing output file stays missing. Copy
   `undecoded_sha256`, `image_id` and `runtime_version` into `StepResult`. Never pass a truncated or
   non-UTF-8 output downstream: the steps that read it are `not_executed`.

Each side starts from the scenario's own datasets; never feed one side's outputs to the other. Return every
plan step, including `bypassed` and `not_executed`. A step left out because an earlier step abended is
`bypassed`; one blocked by a job dependency or a missing input is `not_executed`. `order` lists the steps
that ran, and `final_datasets` every dataset a step wrote.

## Member 3

Connect supplies the snapshot `{path: text}` with JCL, programs and copybooks. For preview, read
`WorkflowPlan` (order, dependencies) and `WorkflowExecution` (per-step stdout, outputs, `final_datasets`).
An approved candidate is identified by `candidate_sha256`; show it with any result.

## Parity rules

`compare_executions` is in `backend/app/pipeline/workflow_parity.py`. A COBOL step that abends makes that
step inconclusive: there is no completed original behaviour to compare with.

`completed`, `abended`, `bypassed`, `not_executed`, `timeout`, `compile_error` and `infra_error` stay distinct.
A step that timed out or did not execute is `inconclusive`, never `match`,
and so is a truncated output. Evidence names the exact
`candidate_sha256`, scenario-suite hash and evidence generation.

## Limits of version 1

Sequential files only; DD names fixed in `ASSIGN`; at most 16 jobs and 12 programs; one creator per dataset.
Return codes above 127 are unsupported (Linux exit
codes wrap at 256, and 128 and above count as an abend). Files are UTF-8 text: EBCDIC, packed decimal and binary fields are not supported.

## Assurance (mutation and targeted tests)

`assure` in `backend/app/pipeline/workflow_assurance.py`; `run_original` is Member 2's runner for one scenario:
`lambda s: run_workflow(candidate, s, "cobol", budget=Budget())`. It returns one JSON document for Studio:
`score_before`, `score_after`, `mutants` (program, jobs, steps, rule ids, source references),
`surviving_mutants` (weak tests), `behavioural_defects` (need repair), `targeted_tests` and `complete`.
Example: `evidence/workflow-bank-batch-assurance.json`. No route serves it yet.
