"""Shared workflow contract (docs/v2/WORKFLOW_CONTRACT.md).

Member 2 produces WorkflowGraph and implements WorkflowRunner. The intelligence side produces
WorkflowPlan and WorkflowCandidate. Studio and Connect read the execution and parity records.
Change this only with agreement of all three."""
from __future__ import annotations

import hashlib
import json
from typing import Literal, Protocol

from pydantic import BaseModel, Field, model_validator, model_serializer

from app.schemas import ExecResult, ExecStatus

from .contracts import Budget, Contract, RuleContract

SCHEMA_VERSION = "1"
ID = r"^[A-Za-z0-9#@$_.&-]{1,64}$"
DD_NAME = r"^[A-Z#@$][A-Z0-9#@$]{0,7}$"


def canonical_sha256(value) -> str:
    """One hash per content, whatever the key order or the process."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---- input: the parsed graph (Member 2) -------------------------------------------------------

class SourceRef(Contract):
    path: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class Dataset(Contract):
    name: str = Field(min_length=1, max_length=128)  # temporary datasets must be unique, e.g. JOB1.&&TEMP
    organization: Literal["line_sequential", "sequential"] = "line_sequential"
    record_length: int | None = Field(default=None, ge=1)
    external: bool = False          # exists before the workflow starts
    content: str | None = None      # instream data (DD *); a scenario may replace it


class Binding(Contract):
    dd: str = Field(pattern=DD_NAME)
    dataset: str | None = None
    # stdin: the dataset feeds ACCEPT. sysout: DISPLAY output, captured as the step's stdout.
    mode: Literal["in", "out", "mod", "inout", "stdin", "sysout"]
    ref: SourceRef

    @model_validator(mode="after")
    def dataset_required(self):
        if (self.dataset is None) != (self.mode == "sysout"):
            raise ValueError("every binding except sysout names a dataset")
        return self


class Condition(Contract):
    """When a step runs: exactly one of all_of, any_of, not_of, or a test on an earlier step of the
    same job. A test on a step that did not run is false. JCL COND= says when to BYPASS a step, so the
    parser must negate it: COND=(8,LE,S1) is {"not_of": {"step": "J.S1", "relation": "ge", "value": 8}}."""
    all_of: tuple[Condition, ...] = ()
    any_of: tuple[Condition, ...] = ()
    not_of: Condition | None = None
    step: str | None = None
    relation: Literal["eq", "ne", "gt", "ge", "lt", "le", "abended"] | None = None
    value: int | None = Field(default=None, ge=0, le=4095)

    @model_validator(mode="after")
    def one_form(self):
        forms = [bool(self.all_of), bool(self.any_of), self.not_of is not None, self.step is not None]
        if sum(forms) != 1:
            raise ValueError("a condition has exactly one form")
        if self.step is None:
            if self.relation is not None or self.value is not None:
                raise ValueError("relation and value belong to a step test")
        elif self.relation is None or (self.value is None) != (self.relation == "abended"):
            raise ValueError("a step test needs a relation, and a value unless it tests for an abend")
        return self

    def references(self) -> set[str]:
        nested = (*self.all_of, *self.any_of, *((self.not_of,) if self.not_of else ()))
        return ({self.step} if self.step else set()).union(*(c.references() for c in nested))


class Step(Contract):
    id: str = Field(pattern=ID)             # "JOBNAME.STEPNAME", unique in the workflow
    program: str = Field(min_length=1)      # PGM=
    source_path: str | None = None          # COBOL file in the snapshot; None: not resolved
    ref: SourceRef                          # the EXEC statement
    bindings: tuple[Binding, ...] = ()
    run_when: Condition | None = None       # raw COND=/IF is at ref
    after_abend: Literal["skip", "even", "only"] = "skip"   # COND=EVEN / ONLY


class Job(Contract):
    id: str = Field(pattern=ID)
    ref: SourceRef
    steps: tuple[Step, ...] = Field(min_length=1)   # in JCL order


class Dependency(Contract):
    before: str
    after: str
    kind: Literal["dataset", "scheduler", "declared"]
    ref: SourceRef | None = None
    detail: str = ""
    inferred: bool = False          # True when no file states this order
    max_return_code: int | None = Field(default=None, ge=0, le=4095)  # only when a source states a limit


class WorkflowGraph(Contract):
    schema_version: Literal["1"] = SCHEMA_VERSION
    name: str = Field(min_length=1)
    jobs: tuple[Job, ...] = Field(min_length=1, max_length=16)
    datasets: tuple[Dataset, ...] = ()
    dependencies: tuple[Dependency, ...] = ()
    unsupported: tuple[str, ...] = ()   # anything the parser could not represent; non-empty is rejected


# ---- the target plan and candidate (intelligence) ---------------------------------------------

class PlanStep(Contract):
    step_id: str
    job_id: str
    program: str
    bindings: tuple[Binding, ...]
    run_when: Condition | None = None
    after_abend: Literal["skip", "even", "only"] = "skip"


class WorkflowPlan(Contract):
    schema_version: Literal["1"] = SCHEMA_VERSION
    graph_sha256: str
    job_order: tuple[str, ...]
    steps: tuple[PlanStep, ...]                 # the execution order
    datasets: tuple[Dataset, ...] = ()
    dependencies: tuple[Dependency, ...] = ()
    generated_by: Literal["deterministic-from-graph"] = "deterministic-from-graph"


class ProgramSource(Contract):
    program: str
    path: str
    cobol_source: str               # copybooks expanded and CALLed programs appended: compile this
    source_map: tuple[dict, ...]    # line ranges back to files (dependencies.source_refs)
    cobol_sha256: str


class ProgramModule(Contract):
    program: str
    python_source: str              # a script or a bundle, ready for ExecuteRequest(language="python")
    explanation: str
    rules: tuple[RuleContract, ...]             # ids are "PROGRAM:id"
    rule_refs: dict[str, tuple[SourceRef, ...]]
    uncertainties: tuple[str, ...] = ()
    cobol_sha256: str
    python_sha256: str
    translation_key: str            # source + context + prompt version + model
    reused: bool = False
    requested_model: str = ""


class WorkflowRule(Contract):
    """A relationship between steps, read from the job graph. Not inferred by a model."""
    id: str
    kind: Literal["dataset_handoff", "condition", "job_order"]
    description: str
    steps: tuple[str, ...]
    refs: tuple[SourceRef, ...] = ()


class WorkflowCandidate(Contract):
    schema_version: Literal["1"] = SCHEMA_VERSION
    plan: WorkflowPlan
    programs: tuple[ProgramSource, ...]
    modules: tuple[ProgramModule, ...]
    workflow_rules: tuple[WorkflowRule, ...] = ()
    uncertainties: tuple[str, ...] = ()
    candidate_sha256: str           # graph + plan + every COBOL and Python hash

    @staticmethod
    def revision(plan: WorkflowPlan, modules) -> str:
        return canonical_sha256({"plan": plan.model_dump(mode="json"),
                                 "modules": {m.program: [m.cobol_sha256, m.python_sha256] for m in modules}})


# ---- execution (Member 2) and parity (intelligence) -------------------------------------------

StepStatus = Literal["completed", "abended", "bypassed", "not_executed", "timeout",
                     "compile_error", "infra_error"]
Side = Literal["cobol", "python"]


class Scenario(Contract):
    id: str = Field(pattern=ID)
    datasets: dict[str, str] = Field(default_factory=dict)  # external dataset name -> content
    description: str = ""
    origin: Literal["initial", "heldout", "generated", "manual"] = "initial"
    absent: tuple[str, ...] = ()        # external datasets with no file at all; an empty one is in `datasets`

    @model_serializer(mode="wrap")
    def _without_empty_absent(self, handler):  # keeps the hash of every scenario without one
        data = handler(self)
        if not self.absent:
            data.pop("absent", None)
        return data


class StepResult(Contract):
    step_id: str
    status: StepStatus
    return_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    outputs: dict[str, str] = Field(default_factory=dict)   # DD -> content after the step
    duration_ms: int = Field(default=0, ge=0)
    truncated: bool = False
    execution_mode: Literal["docker", "mock"] = "docker"
    # copied from ExecResult: decoded text can hide a byte difference
    undecoded_sha256: dict[str, str] | None = None
    image_id: str | None = None
    runtime_version: str | None = None


class WorkflowExecution(Contract):
    scenario_id: str
    side: Side
    candidate_sha256: str
    order: tuple[str, ...]              # steps actually executed, in order
    steps: tuple[StepResult, ...]       # every plan step, including bypassed and not executed
    final_datasets: dict[str, str] = Field(default_factory=dict)
    duration_ms: int = Field(default=0, ge=0)


Verdict = Literal["match", "mismatch", "inconclusive"]


class StepParity(Contract):
    step_id: str
    verdict: Verdict
    differing: tuple[str, ...] = ()     # "status", "return_code", "stdout", "dataset:NAME"
    role: Literal["first_divergence", "root_cause_candidate", "propagated"] | None = None


class ScenarioParity(Contract):
    scenario_id: str
    verdict: Verdict
    order_preserved: bool | None = None
    steps: tuple[StepParity, ...] = ()
    final_datasets: dict[str, Verdict] = Field(default_factory=dict)
    first_divergence: str | None = None


class WorkflowEvidence(Contract):
    candidate_sha256: str
    suite_sha256: str                   # canonical_sha256 of the scenario list
    evidence_generation: int = Field(ge=1)
    scenarios: tuple[ScenarioParity, ...] = ()
    executions: tuple[WorkflowExecution, ...] = ()


class WorkflowRunner(Protocol):
    def __call__(self, candidate: WorkflowCandidate, scenario: Scenario, side: Side, *,
                 budget: Budget) -> WorkflowExecution: ...


# ---- semantics both sides must share ----------------------------------------------------------

def evaluate_condition(condition: Condition, results: dict[str, StepResult]) -> bool:
    if condition.all_of:
        return all(evaluate_condition(c, results) for c in condition.all_of)
    if condition.any_of:
        return any(evaluate_condition(c, results) for c in condition.any_of)
    if condition.not_of is not None:
        return not evaluate_condition(condition.not_of, results)
    result = results.get(condition.step)
    if result is None:
        return False
    if condition.relation == "abended":
        return result.status == "abended"
    if result.status != "completed" or result.return_code is None:
        return False
    a, b = result.return_code, condition.value
    return {"eq": a == b, "ne": a != b, "gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[condition.relation]


def dependency_satisfied(edge: Dependency, before: list[StepResult]) -> bool:
    """VeriShift policy, not JCL: a job starts only if every step of the earlier job completed or was
    bypassed, and the job's return code (the highest of its steps) is within a stated limit."""
    if not before or any(r.status not in ("completed", "bypassed") for r in before):
        return False
    code = max((r.return_code or 0 for r in before if r.status == "completed"), default=0)
    return edge.max_return_code is None or code <= edge.max_return_code


def step_status(result: ExecResult) -> tuple[StepStatus, int | None]:
    """A non-zero exit is the program's return code (RC 4 is normal), unless it shows a crash."""
    if result.status == ExecStatus.ok:
        return "completed", 0
    if result.status != ExecStatus.runtime_error:
        return result.status.value, None
    crashed = (result.exit_code is None or result.exit_code >= 128
               or "Traceback (most recent call last)" in result.stderr
               or ("libcob:" in result.stderr and "error:" in result.stderr))
    return ("abended", result.exit_code) if crashed else ("completed", result.exit_code)
