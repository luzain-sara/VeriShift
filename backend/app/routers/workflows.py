"""Interconnected job workflows. Contract: docs/workflow/CONTRACT.md."""
from typing import Literal, Optional

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from .. import db
from ..errors import api_error
from ..projects import store
from ..workflows import plan as planner
from ..workflows import runner
from ..workflows.model import Plan
from .projects import ProjectId

router = APIRouter(prefix="/api", tags=["workflows"])

MAX_DATASET_CHARS = 500_000
MAX_TOTAL_CHARS = 2_000_000


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: Plan
    modules: dict[str, str] = Field(..., min_length=1, max_length=20, description="program name -> Python source")


class WorkflowRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: int = Field(..., ge=1, le=store.MAX_ID)
    snapshot_id: Optional[int] = Field(default=None, ge=1, le=store.MAX_ID)
    lane: Literal["original", "modernized"]
    inputs: dict[str, str] = Field(default_factory=dict, max_length=50, description="dataset name -> text; replaces the project's data file")
    candidate: Optional[Candidate] = None
    candidate_run_id: Optional[int] = Field(
        default=None, ge=1, le=store.MAX_ID,
        description="run the exact modernized plan and modules of an earlier run, with these inputs")


def _build(project_id: int, snapshot_id: int | None) -> tuple[dict, dict]:
    with db.connect() as c:
        snapshot = store.get_snapshot(c, project_id, snapshot_id)
        files = store.file_contents(c, snapshot["id"])
    return snapshot, planner.build(files)


@router.get("/projects/{project_id}/workflow")
def workflow(project_id: ProjectId, snapshot_id: Optional[int] = None):
    """The original plan parsed from the snapshot's JCL, with everything that blocks running it."""
    snapshot, built = _build(project_id, snapshot_id)
    return {"project_id": project_id, "snapshot_id": snapshot["id"], "supported": built["supported"],
            "plan": built["plan"], "programs": built["programs"], "issues": built["issues"]}


def _size_check(texts, code: str) -> None:
    sizes = [len(t) for t in texts]
    if sizes and (max(sizes) > MAX_DATASET_CHARS or sum(sizes) > MAX_TOTAL_CHARS):
        raise api_error(413, code, f"at most {MAX_DATASET_CHARS} characters each and {MAX_TOTAL_CHARS} in total")


@router.post("/workflow-runs", status_code=202)
def create_run(body: WorkflowRunCreate):
    earlier = None
    if body.candidate_run_id is not None:
        with db.connect() as c:
            earlier = runner.load(c, body.candidate_run_id)
        if not earlier or earlier["project_id"] != body.project_id or earlier["lane"] != "modernized":
            raise api_error(404, "candidate_not_found", "no modernized run with this id in the project")
    # an earlier candidate is run against the sources it was made for, unless the request says otherwise
    wanted = body.snapshot_id or (earlier and earlier["snapshot_id"])
    snapshot, built = _build(body.project_id, wanted)
    if not built["supported"]:
        raise api_error(422, "unsupported_workflow", "the original workflow cannot be run",
                        issues=built["issues"])
    original = built["plan"]
    supplied = sum(x is not None for x in (body.candidate, body.candidate_run_id))
    if supplied != (body.lane == "modernized"):
        raise api_error(422, "invalid_candidate",
                        "a modernized run needs exactly one of candidate or candidate_run_id; an original run neither")
    if body.lane == "original":
        plan, modules = original, built["sources"]
    else:
        if body.candidate is not None:
            plan, modules = body.candidate.plan, body.candidate.modules
        else:
            plan, modules = Plan(**earlier["plan"]), earlier["modules"]
        _size_check(modules.values(), "candidate_too_large")
        issues = planner.validate(plan)
        issues += [planner.issue("missing_program", f"no module for {p}")
                   for p in sorted({s.program for j in plan.jobs for s in j.steps} - set(modules))]
        if issues:
            raise api_error(422, "invalid_candidate", "the modernized plan cannot be run", issues=issues)
        if set(plan.inputs) != set(original.inputs):
            raise api_error(422, "input_mismatch", "both lanes must start from the same input datasets")
        plan = plan.model_copy(update={"jobs": planner.ordered(plan.jobs)[0]})
    inputs = {**built["inputs"], **body.inputs}  # the project's data files, unless the request replaces them
    if set(inputs) != set(original.inputs):
        raise api_error(422, "invalid_inputs", "the input datasets are: " + ", ".join(original.inputs))
    _size_check(inputs.values(), "inputs_too_large")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        waiting = c.execute("SELECT count(*) FROM workflow_runs WHERE status IN ('queued','running')").fetchone()[0]
        if waiting >= runner.MAX_WAITING:
            raise api_error(429, "workflow_queue_full", "too many workflow runs are waiting")
        run_id = runner.create(c, project_id=body.project_id, snapshot_id=snapshot["id"], lane=body.lane,
                               plan=plan, modules=modules, inputs=inputs)
    runner.submit(run_id)
    return {"id": run_id, "status": "queued"}


def _view(run: dict) -> dict:
    run["progress"] = {"done": len(run["steps"]), "total": sum(len(j["steps"]) for j in run["plan"]["jobs"])}
    run["environment"] = "gnucobol-sandbox" if run["lane"] == "original" else "python-sandbox"
    return run


@router.get("/workflow-runs/{run_id}")
def get_run(run_id: ProjectId):
    with db.connect() as c:
        run = runner.load(c, run_id)
    if run is None:
        raise api_error(404, "workflow_run_not_found", "workflow run not found")
    return _view(run)


@router.get("/projects/{project_id}/workflow-runs")
def list_runs(project_id: ProjectId):
    with db.connect() as c:
        store.get_project(c, project_id)
        return [dict(r) for r in c.execute(
            "SELECT id, snapshot_id, lane, status, plan_sha256, candidate_sha256, inputs_sha256, created_at, "
            "finished_at FROM workflow_runs WHERE project_id = ? ORDER BY id DESC LIMIT 200", (project_id,))]
