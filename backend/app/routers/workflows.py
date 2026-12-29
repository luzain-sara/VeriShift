"""Interconnected job workflows. Types and rules: docs/v2/WORKFLOW_CONTRACT.md."""
import hashlib
import json
from typing import Any, Literal, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .. import db
from ..errors import api_error
from ..pipeline.contracts import source_sha256
from ..pipeline.intelligence import IntelligenceError
from ..pipeline.workflow import WorkflowRejected, validate_plan
from ..pipeline.workflow_contracts import Scenario, WorkflowCandidate, canonical_sha256
from ..pipeline_runtime.limits import ConfigurationError
from ..projects import store
from ..workflows import graph, lifecycle, modernize, review, runner
from .projects import ProjectId

router = APIRouter(prefix="/api", tags=["workflows"])

MAX_DATASET_CHARS = 500_000
MAX_TOTAL_CHARS = 2_000_000


class WorkflowRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: int = Field(..., ge=1, le=store.MAX_ID)
    snapshot_id: Optional[int] = Field(default=None, ge=1, le=store.MAX_ID)
    side: Optional[Literal["cobol", "python"]] = None
    lane: Optional[Literal["original", "modernized"]] = Field(
        default=None, description="older name of side: original = cobol, modernized = python")
    datasets: Optional[dict[str, str]] = Field(default=None, max_length=50,
                                               description="external dataset -> text; replaces the project's data file")
    inputs: Optional[dict[str, str]] = Field(default=None, max_length=50, description="older name of datasets")
    scenario_id: str = Field(default="preview", pattern=r"^[A-Za-z0-9#@$_.&-]{1,64}$")
    modules: Optional[dict[str, str]] = Field(default=None, max_length=12, description="program -> Python source")
    absent_datasets: Optional[list[str]] = Field(default=None, max_length=50,
                                                 description="external datasets to run with no file at all")
    candidate: Optional[dict[str, Any]] = Field(default=None, description="a WorkflowCandidate")
    candidate_run_id: Optional[int] = Field(default=None, ge=1, le=store.MAX_ID,
                                            description="use exactly the candidate of an earlier run")
    parent_run_id: Optional[int] = Field(default=None, ge=1, le=store.MAX_ID,
                                         description="the run whose candidate these modules replace (a repair)")


class ModernizationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_id: Optional[int] = Field(default=None, ge=1, le=store.MAX_ID)
    datasets: Optional[dict[str, str]] = Field(default=None, max_length=50)
    inputs: Optional[dict[str, str]] = Field(default=None, max_length=50, description="older name of datasets")
    scenario_id: str = Field(default="preview", pattern=r"^[A-Za-z0-9#@$_.&-]{1,64}$")


class WorkflowRepairCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference_run_id: int = Field(..., ge=1, le=store.MAX_ID, description="the COBOL run of the same scenario")
    expected_candidate_sha256: str = Field(..., min_length=64, max_length=64)


class WorkflowReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer: str = Field(..., min_length=1, max_length=100)
    decision: Literal["approve", "reject"]
    comment: str = Field(default="", max_length=2000)
    expected_candidate_sha256: str = Field(..., min_length=64, max_length=64)
    expected_evidence_revision: Optional[str] = Field(default=None, min_length=64, max_length=64,
                                                      description="required to approve")


class WorkflowEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    editor: str = Field(..., min_length=1, max_length=100)
    modules: dict[str, str] = Field(..., min_length=1, max_length=12, description="program -> new Python source")
    comment: str = Field(default="", max_length=2000)
    expected_candidate_sha256: str = Field(..., min_length=64, max_length=64)


def _intake(project_id: int, snapshot_id: int | None) -> tuple[dict, dict, graph.Intake]:
    with db.connect() as c:
        snapshot = store.get_snapshot(c, project_id, snapshot_id)
        files = store.file_contents(c, snapshot["id"])
    return snapshot, files, graph.intake(files)


@router.get("/projects/{project_id}/workflow")
def workflow(project_id: ProjectId, snapshot_id: Optional[int] = None):
    """The WorkflowGraph and WorkflowPlan of the snapshot, or why it cannot run."""
    snapshot, files, found = _intake(project_id, snapshot_id)
    ready = found.prepared
    return {"project_id": project_id, "snapshot_id": snapshot["id"], "supported": ready is not None,
            "problems": found.problems,
            "graph": ready.graph.model_dump(mode="json") if ready else None,
            "plan": ready.plan.model_dump(mode="json") if ready else None,
            "input_datasets": sorted(d.name for d in ready.graph.datasets if d.external) if ready else [],
            "default_datasets": sorted(found.defaults),
            "issues": [{"code": "unsupported", "message": p} for p in found.problems],
            "programs": [p.program for p in ready.programs] if ready else []}


def _size_check(texts, code: str) -> None:
    sizes = [len(t) for t in texts]
    if sizes and (max(sizes) > MAX_DATASET_CHARS or sum(sizes) > MAX_TOTAL_CHARS):
        raise api_error(413, code, f"at most {MAX_DATASET_CHARS} characters each and {MAX_TOTAL_CHARS} in total")


def _submitted(candidate: dict, ready) -> WorkflowCandidate:
    """The submitted plan is checked against this snapshot, and every hash against its source."""
    try:
        parsed = WorkflowCandidate.model_validate_json(json.dumps(candidate))
        validate_plan(ready.graph, parsed.plan)
    except ValidationError:
        raise api_error(422, "invalid_candidate", "not a WorkflowCandidate", problems=[])
    except WorkflowRejected as rejected:
        raise api_error(422, "invalid_candidate", "the plan does not fit this workflow",
                        problems=list(rejected.problems)[:20])
    cobol = {p.program: (p.cobol_sha256, p.cobol_source) for p in ready.programs}
    if ({p.program: (p.cobol_sha256, p.cobol_source) for p in parsed.programs} != cobol
            or any(m.program not in cobol or m.cobol_sha256 != cobol[m.program][0]
                   or m.python_sha256 != source_sha256(m.python_source) for m in parsed.modules)
            or parsed.candidate_sha256 != WorkflowCandidate.revision(parsed.plan, parsed.modules)):
        raise api_error(422, "invalid_candidate", "sources or hashes do not match this snapshot", problems=[])
    return parsed


def _datasets(body) -> dict[str, str]:
    if body.datasets is not None and body.inputs is not None and body.datasets != body.inputs:
        raise api_error(422, "conflicting_fields", "datasets and inputs differ; send only datasets")
    return body.datasets or body.inputs or {}


def _side(body) -> str:
    old = {"original": "cobol", "modernized": "python"}.get(body.lane)
    if body.side and old and body.side != old:
        raise api_error(422, "conflicting_fields", "side and lane differ; send only side")
    if not (body.side or old):
        raise api_error(422, "invalid_request", "side is required")
    return body.side or old


def _ready(found: graph.Intake):
    if found.prepared is None:
        raise api_error(422, "unsupported_workflow", "the workflow cannot be run", problems=found.problems)
    return found.prepared


def _scenario(found: graph.Intake, datasets: dict[str, str], scenario_id: str,
              absent: tuple[str, ...] = ()) -> Scenario:
    external = {d.name for d in found.prepared.graph.datasets if d.external}
    supplied = {k: v for k, v in {**found.defaults, **datasets}.items() if k not in absent}
    stdin = {b.dataset for s in found.prepared.plan.steps for b in s.bindings if b.mode == "stdin"}
    if not set(absent) <= external - set(datasets) - stdin:
        raise api_error(422, "invalid_inputs", "absent_datasets must name external input files that are not "
                                               "also supplied: " + ", ".join(sorted(external)))
    if not external <= set(supplied) | set(absent) or not set(datasets) <= external:
        raise api_error(422, "invalid_inputs", "the input datasets are: " + ", ".join(sorted(external)))
    _size_check(supplied.values(), "inputs_too_large")
    return Scenario(id=scenario_id, datasets=supplied, absent=tuple(sorted(set(absent))), origin="manual")


def _require_room(conn) -> None:
    waiting = conn.execute("SELECT count(*) FROM workflow_runs WHERE status IN ('queued','running')").fetchone()[0]
    if waiting >= runner.MAX_WAITING:
        raise api_error(429, "workflow_queue_full", "too many workflow runs are waiting")


def _earlier(project_id: int, run_id: int) -> dict:
    with db.connect() as c:
        run = runner.load(c, run_id)
    if not run or run["project_id"] != project_id:
        raise api_error(404, "candidate_not_found", "no run with a Python candidate has this id in the project")
    if not run["candidate"]["modules"]:
        if run["status"] in ("queued", "running"):
            raise api_error(409, "candidate_not_ready", "that run has no candidate yet")
        raise api_error(404, "candidate_not_found", "no run with a Python candidate has this id in the project")
    return run


@router.post("/projects/{project_id}/workflow-modernizations", status_code=202)
def modernize_workflow(project_id: ProjectId, body: ModernizationCreate):
    """Translates every program with Gemini, then runs the Python on the scenario's datasets. The id
    returned is a workflow run: poll it, and pass it as candidate_run_id."""
    datasets = _datasets(body)
    snapshot, _, found = _intake(project_id, body.snapshot_id)
    ready = _ready(found)
    scenario = _scenario(found, datasets, body.scenario_id)
    request = canonical_sha256([snapshot["id"], canonical_sha256(scenario)])
    try:
        gateway = modernize.gateway_factory()
    except (IntelligenceError, ConfigurationError) as e:
        raise api_error(503, "gemini_unavailable", "Gemini is not configured on this backend",
                        error=getattr(e, "code", "configuration"))
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        same = c.execute("SELECT id, status, stage FROM workflow_runs WHERE project_id = ? AND request_sha256 = ? "
                         "AND status IN ('queued','running')", (project_id, request)).fetchone()
        if same is None:
            _require_room(c)
            run_id = runner.create(c, project_id=project_id, snapshot_id=snapshot["id"], side="python",
                                   candidate=runner.candidate_of(ready, {}), scenario=scenario,
                                   origin="generated", request_sha256=request)
    if same is None:
        modernize.submit(run_id, ready, gateway)
    else:
        getattr(gateway, "close", lambda: None)()
    return {"id": same["id"] if same else run_id, "candidate_run_id": same["id"] if same else run_id,
            "status": same["status"] if same else "queued", "stage": same["stage"] if same else "queued",
            "snapshot_id": snapshot["id"], "duplicate": same is not None}


@router.post("/workflow-runs", status_code=202)
def create_run(body: WorkflowRunCreate):
    side, datasets = _side(body), _datasets(body)
    given = [x for x in (body.modules, body.candidate, body.candidate_run_id) if x is not None]
    if len(given) > 1 or side == "python" and not given:
        raise api_error(422, "invalid_candidate", "give one of modules, candidate or candidate_run_id "
                        "(required for side python)", problems=[])
    modules, submitted, ignored = body.modules, body.candidate, []
    # older shape {plan, modules: {program: python}}: the backend's own plan is used
    if submitted is not None and isinstance(submitted.get("modules"), dict):
        if set(submitted) - {"plan", "modules"} or not all(
                isinstance(v, str) for v in submitted["modules"].values()):
            raise api_error(422, "invalid_candidate", "not a WorkflowCandidate", problems=[])
        ignored = ["candidate.plan"] if "plan" in submitted else []
        modules, submitted = submitted["modules"], None
    earlier = None
    if body.candidate_run_id is not None:
        earlier = _earlier(body.project_id, body.candidate_run_id)
    parent = body.parent_run_id
    if parent is not None:
        _earlier(body.project_id, parent)
    # an earlier candidate is run against the sources it was made for, unless the request says otherwise
    snapshot, _, found = _intake(body.project_id, body.snapshot_id or (earlier and earlier["snapshot_id"]))
    ready = _ready(found)
    origin = "submitted"
    if modules is not None:
        _size_check(modules.values(), "candidate_too_large")
        lacking = sorted({p.program for p in ready.programs} - set(modules))
        if lacking:
            raise api_error(422, "invalid_candidate", "no module for " + ", ".join(lacking), problems=[])
        candidate = runner.candidate_of(ready, modules)
    elif submitted is not None or earlier is not None:
        candidate = _submitted(submitted or earlier["candidate"], ready)
        _size_check([m.python_source for m in candidate.modules], "candidate_too_large")
        if side == "python" and {m.program for m in candidate.modules} != {p.program for p in ready.programs}:
            raise api_error(422, "invalid_candidate", "the candidate has no module for every program", problems=[])
        if earlier is not None:
            origin, parent = earlier["origin"] or "submitted", parent or earlier["id"]
    else:
        candidate, origin = runner.candidate_of(ready, {}), "original"
    scenario = _scenario(found, datasets, body.scenario_id, tuple(body.absent_datasets or ()))
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        _require_room(c)
        run_id = runner.create(c, project_id=body.project_id, snapshot_id=snapshot["id"], side=side,
                               candidate=candidate, scenario=scenario, origin=origin, parent_run_id=parent)
    runner.submit(run_id)
    return {"id": run_id, "status": "queued", "candidate_sha256": candidate.candidate_sha256, "ignored": ignored}


_LANE = {"cobol": "original", "python": "modernized"}
_REASONS = (("the step's condition is false", "condition_false"), ("abended", "after_abend"),
            ("above return code", "job_condition"), ("input was not produced", "missing_input"),
            ("output or execution limit", "run_limit"), ("did not finish", "dependency_not_finished"))


def _step_view(result: dict, planned) -> dict:
    """The stored StepResult plus the names the first workflow API used. `status` is unchanged."""
    status, text = result["status"], result["stderr"]
    reason = None
    if status in ("bypassed", "not_executed"):
        reason = next((code for words, code in _REASONS if words in text), None)
    state = {"completed": "succeeded", "bypassed": "skipped_condition" if reason in (
        "condition_false", "job_condition") else "not_reached", "not_executed": "not_reached"}.get(status, status)
    if status == "completed":
        written = {b.dd for b in planned.bindings if b.mode in ("out", "mod", "inout")}
        if written - set(result["outputs"]):
            state, reason = "missing_output", "missing_output"
        elif result.get("undecoded_sha256"):
            state, reason = "invalid_output", "invalid_output"
    return {**result, "job": planned.job_id, "step": planned.step_id.split(".", 1)[-1], "program": planned.program,
            "state": state, "reason": reason, "rc": result["return_code"]}


def _dataset_view(run: dict) -> dict:
    """dataset -> {content, sha256, from}: the scenario's inputs, then what the steps wrote."""
    execution = run["execution"]
    if not execution:
        return {}
    ran = set(execution["order"])
    source = {b["dataset"]: s["step_id"] for s in run["candidate"]["plan"]["steps"] if s["step_id"] in ran
              for b in s["bindings"] if b["mode"] in ("out", "mod", "inout")}
    return {name: {"content": text, "sha256": hashlib.sha256(text.encode()).hexdigest(),
                   "from": source.get(name, "input")}
            for name, text in {**run["scenario"]["datasets"], **execution["final_datasets"]}.items()}


@router.get("/workflow-runs/{run_id}")
def get_run(run_id: ProjectId):
    """`execution` is a WorkflowExecution once finished; `steps` fills while it runs."""
    with db.connect() as c:
        run = runner.load(c, run_id)
    if run is None:
        raise api_error(404, "workflow_run_not_found", "workflow run not found")
    candidate = WorkflowCandidate.model_validate_json(json.dumps(run["candidate"]))
    planned = {p.step_id: p for p in candidate.plan.steps}
    run["progress"] = {"done": len(run["steps"]), "total": len(planned)}
    run["steps"] = [_step_view(r, planned[r["step_id"]]) for r in run["steps"]]
    run["candidate_sha256"] = run["candidate_sha256"] if run["origin"] != "generated" or candidate.modules else None
    run["has_candidate"] = bool(candidate.modules)
    run["lane"] = _LANE[run["side"]]
    run["environment"] = "gnucobol-sandbox" if run["side"] == "cobol" else "python-sandbox"
    run["modules"] = {m.program: m.python_source for m in candidate.modules}
    run["datasets"] = _dataset_view(run)
    del run["request_sha256"]
    return run


@router.get("/workflow-runs/{run_id}/parity")
def get_parity(run_id: ProjectId, reference_run_id: int = Query(..., ge=1, le=store.MAX_ID)):
    """Compares a finished Python run with a finished COBOL run of the same snapshot, plan and scenario."""
    return lifecycle.parity(run_id, reference_run_id)


@router.post("/workflow-runs/{run_id}/repair", status_code=201)
def repair_workflow(run_id: ProjectId, body: WorkflowRepairCreate):
    """Asks Gemini to repair the module of the first divergent step and queues the new candidate as a
    child run. It is not verified and not approved; run every scenario again, then read the judgement."""
    return lifecycle.propose_repair(run_id, body.reference_run_id, body.expected_candidate_sha256, _require_room)


@router.get("/workflow-runs/{run_id}/judgement")
def get_judgement(run_id: ProjectId):
    """This run's candidate against the one it replaced, on every retained scenario. Not an approval."""
    return lifecycle.judgement(run_id)


@router.get("/workflow-runs/{run_id}/review")
def get_review(run_id: ProjectId):
    """Whether this run's candidate can be accepted, what blocks it, and the recorded decisions."""
    return review.state(run_id)


@router.post("/workflow-runs/{run_id}/reviews", status_code=201)
def add_review(run_id: ProjectId, body: WorkflowReviewCreate):
    """A person's local Accept or Reject. It never deploys or writes to the mainframe."""
    return review.decide(run_id, body.reviewer, body.decision, body.comment, body.expected_candidate_sha256,
                         body.expected_evidence_revision)


@router.post("/workflow-runs/{run_id}/edit", status_code=201)
def edit_candidate(run_id: ProjectId, body: WorkflowEdit):
    """Stores the edited modules as a new candidate in a child run. It must be verified again."""
    _size_check(body.modules.values(), "candidate_too_large")
    return review.edit(run_id, body.editor, body.modules, body.comment, body.expected_candidate_sha256,
                       _require_room)


@router.get("/projects/{project_id}/workflow-runs")
def list_runs(project_id: ProjectId):
    with db.connect() as c:
        store.get_project(c, project_id)
        rows = c.execute(
            "SELECT id, snapshot_id, side, status, stage, origin, parent_run_id, error_code, candidate_sha256, "
            "plan_sha256, scenario_sha256, created_at, finished_at, "
            "json_array_length(candidate, '$.modules') AS modules FROM workflow_runs "
            "WHERE project_id = ? ORDER BY id DESC LIMIT 200", (project_id,)).fetchall()
    return [{**{k: r[k] for k in r.keys() if k != "modules"}, "lane": _LANE[r["side"]],
             "has_candidate": r["modules"] > 0,
             "candidate_sha256": r["candidate_sha256"] if r["origin"] != "generated" or r["modules"] else None}
            for r in rows]
