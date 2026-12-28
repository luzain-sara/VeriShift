"""Interconnected job workflows. Types and rules: docs/v2/WORKFLOW_CONTRACT.md."""
import json
from typing import Any, Literal, Optional

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .. import db
from ..errors import api_error
from ..pipeline.contracts import source_sha256
from ..pipeline.workflow import WorkflowRejected, validate_plan
from ..pipeline.workflow_contracts import Scenario, WorkflowCandidate
from ..projects import store
from ..workflows import graph, runner
from .projects import ProjectId

router = APIRouter(prefix="/api", tags=["workflows"])

MAX_DATASET_CHARS = 500_000
MAX_TOTAL_CHARS = 2_000_000


class WorkflowRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: int = Field(..., ge=1, le=store.MAX_ID)
    snapshot_id: Optional[int] = Field(default=None, ge=1, le=store.MAX_ID)
    side: Literal["cobol", "python"]
    datasets: dict[str, str] = Field(default_factory=dict, max_length=50,
                                     description="external dataset -> text; replaces the project's data file")
    scenario_id: str = Field(default="preview", pattern=r"^[A-Za-z0-9#@$_.&-]{1,64}$")
    modules: Optional[dict[str, str]] = Field(default=None, max_length=12, description="program -> Python source")
    candidate: Optional[dict[str, Any]] = Field(default=None, description="a WorkflowCandidate")
    candidate_run_id: Optional[int] = Field(default=None, ge=1, le=store.MAX_ID,
                                            description="use exactly the candidate of an earlier run")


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
            "default_datasets": sorted(found.defaults)}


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


@router.post("/workflow-runs", status_code=202)
def create_run(body: WorkflowRunCreate):
    given = [x for x in (body.modules, body.candidate, body.candidate_run_id) if x is not None]
    if len(given) > 1 or body.side == "python" and not given:
        raise api_error(422, "invalid_candidate", "give one of modules, candidate or candidate_run_id "
                        "(required for side python)", problems=[])
    earlier = None
    if body.candidate_run_id is not None:
        with db.connect() as c:
            earlier = runner.load(c, body.candidate_run_id)
        if not earlier or earlier["project_id"] != body.project_id or not earlier["candidate"]["modules"]:
            raise api_error(404, "candidate_not_found", "no run with a Python candidate has this id in the project")
    # an earlier candidate is run against the sources it was made for, unless the request says otherwise
    snapshot, _, found = _intake(body.project_id, body.snapshot_id or (earlier and earlier["snapshot_id"]))
    ready = found.prepared
    if ready is None:
        raise api_error(422, "unsupported_workflow", "the workflow cannot be run", problems=found.problems)
    if body.modules is not None:
        _size_check(body.modules.values(), "candidate_too_large")
        lacking = sorted({p.program for p in ready.programs} - set(body.modules))
        if lacking:
            raise api_error(422, "invalid_candidate", "no module for " + ", ".join(lacking), problems=[])
        candidate = runner.candidate_of(ready, body.modules)
    elif body.candidate is not None or earlier is not None:
        candidate = _submitted(body.candidate or earlier["candidate"], ready)
        _size_check([m.python_source for m in candidate.modules], "candidate_too_large")
        if body.side == "python" and {m.program for m in candidate.modules} != {p.program for p in ready.programs}:
            raise api_error(422, "invalid_candidate", "the candidate has no module for every program", problems=[])
    else:
        candidate = runner.candidate_of(ready, {})
    external = {d.name for d in ready.graph.datasets if d.external}
    supplied = {**found.defaults, **body.datasets}
    if not external <= set(supplied) or not set(body.datasets) <= external:
        raise api_error(422, "invalid_inputs", "the input datasets are: " + ", ".join(sorted(external)))
    _size_check(supplied.values(), "inputs_too_large")
    scenario = Scenario(id=body.scenario_id, datasets=supplied, origin="manual")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        waiting = c.execute("SELECT count(*) FROM workflow_runs WHERE status IN ('queued','running')").fetchone()[0]
        if waiting >= runner.MAX_WAITING:
            raise api_error(429, "workflow_queue_full", "too many workflow runs are waiting")
        run_id = runner.create(c, project_id=body.project_id, snapshot_id=snapshot["id"], side=body.side,
                               candidate=candidate, scenario=scenario)
    runner.submit(run_id)
    return {"id": run_id, "status": "queued", "candidate_sha256": candidate.candidate_sha256}


@router.get("/workflow-runs/{run_id}")
def get_run(run_id: ProjectId):
    """`execution` is a WorkflowExecution once finished; `steps` fills while it runs."""
    with db.connect() as c:
        run = runner.load(c, run_id)
    if run is None:
        raise api_error(404, "workflow_run_not_found", "workflow run not found")
    run["progress"] = {"done": len(run["steps"]), "total": len(run["candidate"]["plan"]["steps"])}
    return run


@router.get("/projects/{project_id}/workflow-runs")
def list_runs(project_id: ProjectId):
    with db.connect() as c:
        store.get_project(c, project_id)
        return [dict(r) for r in c.execute(
            "SELECT id, snapshot_id, side, status, candidate_sha256, plan_sha256, scenario_sha256, created_at, "
            "finished_at FROM workflow_runs WHERE project_id = ? ORDER BY id DESC LIMIT 200", (project_id,))]
