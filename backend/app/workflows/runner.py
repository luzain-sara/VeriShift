"""Stores workflow runs and executes them one at a time in a background thread. A run is written
once and never reused: a repaired candidate is a new run, so earlier evidence stays as it was."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor

from .. import db
from ..pipeline.contracts import Budget, source_sha256
from ..pipeline.workflow import PreparedWorkflow
from ..pipeline.workflow_contracts import ProgramModule, Scenario, WorkflowCandidate, canonical_sha256
from . import execution

log = logging.getLogger(__name__)
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workflow")  # memory bound: one at a time
MAX_WAITING = 20
_JSON = ("candidate", "scenario", "steps", "execution", "problems", "ai_calls")


def candidate_of(prepared: PreparedWorkflow, modules: dict[str, str]) -> WorkflowCandidate:
    """A candidate for Python that was submitted as plain modules (not translated here)."""
    cobol = {p.program: p.cobol_sha256 for p in prepared.programs}
    built = tuple(ProgramModule(
        program=name, python_source=text, explanation="submitted to the workflow API", rules=(), rule_refs={},
        cobol_sha256=cobol[name], python_sha256=source_sha256(text), translation_key="submitted")
        for name, text in sorted(modules.items()) if name in cobol)
    return WorkflowCandidate(plan=prepared.plan, programs=prepared.programs, modules=built,
                             candidate_sha256=WorkflowCandidate.revision(prepared.plan, built))


def create(conn, *, project_id: int, snapshot_id: int, side: str, candidate: WorkflowCandidate,
           scenario: Scenario, origin: str, request_sha256: str | None = None,
           parent_run_id: int | None = None) -> int:
    return conn.execute(
        "INSERT INTO workflow_runs (project_id, snapshot_id, side, status, candidate, candidate_sha256, "
        "plan_sha256, scenario, scenario_sha256, steps, created_at, origin, request_sha256, parent_run_id, stage) "
        "VALUES (?,?,?,'queued',?,?,?,?,?,'[]',?,?,?,?,'queued')",
        (project_id, snapshot_id, side, candidate.model_dump_json(), candidate.candidate_sha256,
         canonical_sha256(candidate.plan), scenario.model_dump_json(), canonical_sha256(scenario),
         db.now(), origin, request_sha256, parent_run_id)).lastrowid


def load(conn, run_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    run = dict(row)
    for key in _JSON:
        run[key] = json.loads(run[key]) if run[key] else None
    return run


def submit(run_id: int, expected: str = "queued") -> None:
    _worker.submit(_run, run_id, expected)


def update(run_id: int, **values) -> None:
    columns = ", ".join(f"{k} = ?" for k in values)  # keys come from this module only
    with db.connect() as c:
        c.execute(f"UPDATE workflow_runs SET {columns} WHERE id = ?", (*values.values(), run_id))


def _run(run_id: int, expected: str) -> None:
    try:
        with db.connect() as c:
            row = c.execute("SELECT side, status, candidate, scenario FROM workflow_runs WHERE id = ?",
                            (run_id,)).fetchone()
        if row is None or row["status"] != expected:
            return
        update(run_id, status="running", stage="executing")
        steps: list[dict] = []

        def publish(result) -> None:
            steps.append(result.model_dump(mode="json"))
            update(run_id, steps=json.dumps(steps))

        candidate = WorkflowCandidate.model_validate_json(row["candidate"])
        done = execution.run_workflow(
            candidate,
            Scenario.model_validate_json(row["scenario"]), row["side"], budget=Budget(), on_step=publish)
        update(run_id, status=execution.run_status(candidate, done), stage="finished", execution=done.model_dump_json(),
               finished_at=db.now())
    except Exception as error:  # type only: the message can contain source code
        log.error("workflow run %s failed: %s", run_id, type(error).__name__)
        update(run_id, status="incomplete", stage="finished", error_code="internal_error", finished_at=db.now())
