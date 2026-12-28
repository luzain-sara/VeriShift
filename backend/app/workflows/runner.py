"""Stores workflow runs and executes them one at a time in a background thread. A run is written
once and never reused: a repaired candidate is a new run, so earlier evidence stays as it was."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor

from .. import db
from ..schemas import Language
from . import engine
from .model import Plan

log = logging.getLogger(__name__)
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workflow")  # memory bound: one at a time
MAX_WAITING = 20
_JSON = ("plan", "inputs", "modules", "steps", "datasets")


def canonical(value) -> str:
    return engine.sha(json.dumps(value, sort_keys=True, separators=(",", ":")))


def create(conn, *, project_id: int, snapshot_id: int, lane: str, plan: Plan, modules: dict, inputs: dict) -> int:
    dumped = plan.model_dump()
    return conn.execute(
        "INSERT INTO workflow_runs (project_id, snapshot_id, lane, status, plan, plan_sha256, modules, "
        "candidate_sha256, inputs, inputs_sha256, steps, datasets, created_at) "
        "VALUES (?,?,?,'queued',?,?,?,?,?,?,'[]','{}',?)",
        (project_id, snapshot_id, lane, json.dumps(dumped), canonical(dumped), json.dumps(modules),
         canonical({"plan": dumped, "modules": modules}) if lane == "modernized" else None,
         json.dumps(inputs), canonical(inputs), db.now())).lastrowid


def load(conn, run_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    run = dict(row)
    for key in _JSON:
        run[key] = json.loads(run[key])
    return run


def submit(run_id: int) -> None:
    _worker.submit(_run, run_id)


def _update(run_id: int, **values) -> None:
    columns = ", ".join(f"{k} = ?" for k in values)  # keys come from this module only
    with db.connect() as c:
        c.execute(f"UPDATE workflow_runs SET {columns} WHERE id = ?", (*values.values(), run_id))


def _run(run_id: int) -> None:
    try:
        with db.connect() as c:
            run = load(c, run_id)
        if run is None or run["status"] != "queued":
            return
        _update(run_id, status="running")
        steps: list[dict] = []

        def publish(record: dict) -> None:
            steps.append(record)
            _update(run_id, steps=json.dumps(steps))

        language = Language.cobol if run["lane"] == "original" else Language.python
        result = engine.execute(Plan(**run["plan"]), run["modules"], language, run["inputs"], on_step=publish)
        _update(run_id, status=result["status"], steps=json.dumps(result["steps"]),
                datasets=json.dumps(result["datasets"]), finished_at=db.now())
    except Exception as error:  # type only: the message can contain source code
        log.error("workflow run %s failed: %s", run_id, type(error).__name__)
        _update(run_id, status="incomplete", error_code="internal_error", finished_at=db.now())
