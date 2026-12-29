"""The shared WorkflowRunner (docs/v2/WORKFLOW_CONTRACT.md, "Member 2: runner"). Each step is one
sandbox run. Datasets live only in this call and are seeded from the plan and the scenario, so one
side can never read what the other wrote."""
import time
from typing import Callable

from ..executor import sandbox
from ..pipeline.contracts import Budget, BudgetExceeded
from ..pipeline.workflow_contracts import (Scenario, Side, StepResult, WorkflowCandidate, WorkflowExecution,
                                           dependency_satisfied, evaluate_condition, step_status)
from ..schemas import ExecResult, Language, TestCase

MAX_RUN_CHARS = 20_000_000  # output kept by one run; the sandbox already limits each step
_READS, _WRITES = ("in", "inout", "mod"), ("out", "mod", "inout")
_STOPPED = ("not_executed", "timeout", "compile_error", "infra_error")


def initial_datasets(candidate: WorkflowCandidate, scenario: Scenario) -> dict[str, str]:
    data = {d.name: d.content for d in candidate.plan.datasets if d.content is not None}
    data.update(scenario.datasets)
    for name in scenario.absent:  # never replaced by the project's default content
        data.pop(name, None)
    missing = sorted(d.name for d in candidate.plan.datasets
                     if d.external and d.name not in data and d.name not in scenario.absent)
    if missing:
        raise ValueError("no content for external dataset " + ", ".join(missing))
    return data


def _bytes_lost(result: ExecResult, dd: str) -> bool:
    return result.truncated or f"file:{dd}" in (result.undecoded_sha256 or {})


def run_workflow(candidate: WorkflowCandidate, scenario: Scenario, side: Side, *, budget: Budget,
                 run_step: Callable[..., ExecResult] | None = None,
                 on_step: Callable[[StepResult], None] | None = None) -> WorkflowExecution:
    run_step = run_step or sandbox.run_case
    language = Language.cobol if side == "cobol" else Language.python
    sources = ({p.program: p.cobol_source for p in candidate.programs} if side == "cobol"
               else {m.program: m.python_source for m in candidate.modules})
    plan = candidate.plan
    lacking = sorted({s.program for s in plan.steps} - set(sources))
    if lacking:
        raise ValueError("no source for " + ", ".join(lacking))
    data = initial_datasets(candidate, scenario)
    results: dict[str, StepResult] = {}
    order: list[str] = []
    gates: dict[str, tuple[str, str] | None] = {}  # job -> why it does not start
    produced = executions = 0
    started = time.monotonic()

    def gate(job: str) -> tuple[str, str] | None:
        for edge in plan.dependencies:
            if edge.after != job:
                continue
            before = [results[s.step_id] for s in plan.steps if s.job_id == edge.before]
            if not dependency_satisfied(edge, before):
                over = dependency_satisfied(edge.model_copy(update={"max_return_code": None}), before)
                return ("bypassed", f"job {edge.before} is above return code {edge.max_return_code}") if over \
                    else ("not_executed", f"job {edge.before} did not finish")
        return None

    for step in plan.steps:
        if step.job_id not in gates:
            gates[step.job_id] = gate(step.job_id)
        same_job = [results[s.step_id] for s in plan.steps if s.job_id == step.job_id and s.step_id in results]
        abended = any(r.status == "abended" for r in same_job)
        readable = [b for b in step.bindings if b.mode in _READS or b.mode == "stdin"]
        absent = [b.dataset for b in readable
                  if b.mode != "mod" and b.dataset not in data and b.dataset not in scenario.absent]
        skip: tuple[str, str] | None = None
        if gates[step.job_id]:
            skip = gates[step.job_id]
        elif any(r.status in _STOPPED for r in same_job):
            skip = "not_executed", "an earlier step of the job did not finish"
        elif (abended and step.after_abend == "skip") or (not abended and step.after_abend == "only"):
            skip = "bypassed", "an earlier step abended" if abended else "no earlier step abended"
        elif step.run_when is not None and not evaluate_condition(step.run_when, results):
            skip = "bypassed", "the step's condition is false"
        elif absent:
            skip = "not_executed", "input was not produced: " + ", ".join(absent)
        elif produced > MAX_RUN_CHARS or executions >= budget.max_executions:
            skip = "not_executed", "the run reached its output or execution limit"
        else:
            try:
                budget.remaining_seconds()
            except BudgetExceeded as error:
                skip = "not_executed", str(error)

        if skip:
            result = StepResult(step_id=step.step_id, status=skip[0], stderr=skip[1])
        else:
            written = [b for b in step.bindings if b.mode in _WRITES]
            stdin = next((data.get(b.dataset, "") for b in step.bindings if b.mode == "stdin"), "")
            case = TestCase(id=step.step_id, stdin=stdin,
                            # a declared absent input gets no file at all: the program's OPEN decides
                            files={b.dd: data.get(b.dataset, "") for b in step.bindings if b.mode in _READS
                                   and (b.dataset in data or b.dataset not in scenario.absent)},
                            output_files=[b.dd for b in written])
            raw = run_step(language, sources[step.program], case, timeout=budget.case_timeout,
                           bindings={b.dd: b.dd for b in step.bindings if b.mode in _READS + _WRITES})
            executions += 1
            status, code = step_status(raw)
            produced += len(raw.stdout) + len(raw.stderr) + sum(map(len, raw.output_files.values()))
            over = produced > MAX_RUN_CHARS  # keep none of it, so the stored run stays bounded
            result = StepResult(
                step_id=step.step_id, status=status, return_code=code, duration_ms=raw.duration_ms,
                stdout="" if over else raw.stdout, stderr="the run's output limit was exceeded" if over else raw.stderr,
                outputs={} if over else raw.output_files, truncated=raw.truncated or over,
                execution_mode=raw.execution_mode, undecoded_sha256=raw.undecoded_sha256,
                image_id=raw.image_id, runtime_version=raw.runtime_version)
            if status in ("completed", "abended", "timeout"):
                order.append(step.step_id)
            if status in ("completed", "abended"):
                for b in written:
                    if over or _bytes_lost(raw, b.dd):
                        data.pop(b.dataset, None)  # never passed downstream
                    elif b.dd in raw.output_files:  # a missing output stays missing
                        data[b.dataset] = raw.output_files[b.dd]
        results[step.step_id] = result
        if on_step:
            on_step(result)

    return WorkflowExecution(
        scenario_id=scenario.id, side=side, candidate_sha256=candidate.candidate_sha256, order=tuple(order),
        steps=tuple(results[s.step_id] for s in plan.steps), final_datasets=data,
        duration_ms=int((time.monotonic() - started) * 1000))


def run_status(candidate: WorkflowCandidate, execution: WorkflowExecution) -> str:
    """For display: a run with an infrastructure failure is never passed or failed behaviour, and a
    completed step that did not write a file its JCL creates is a failure."""
    statuses = {s.status for s in execution.steps}
    if "infra_error" in statuses:
        return "incomplete"
    bound = {s.step_id: {b.dd for b in s.bindings if b.mode in _WRITES} for s in candidate.plan.steps}
    missing = any(s.status == "completed" and bound[s.step_id] - set(s.outputs) for s in execution.steps)
    return "completed" if statuses <= {"completed", "bypassed"} and not missing else "failed"
