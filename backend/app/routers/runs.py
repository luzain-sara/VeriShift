import hashlib
import json
from datetime import datetime, timezone
from typing import Callable, Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from .. import db, pipeline_hooks
from ..reports import validate_versioned
from ..schemas import (CandidateEdit, Review, ReviewCreate, ReviewDecision, Run, RunCreate,
                       RunResultsUpdate, RunStatus)

router = APIRouter(prefix="/api/runs", tags=["runs"])

# Allowed status transitions. Setting the same status again is always allowed.
#  pending   -> running | completed | failed   (completed directly = one-shot import; legacy behaviour)
#  running   -> completed | failed
#  completed -> running | pending              (reverification / candidate edit)
#  failed    -> running | pending
ALLOWED = {
    RunStatus.pending: {RunStatus.running, RunStatus.completed, RunStatus.failed},
    RunStatus.running: {RunStatus.completed, RunStatus.failed},
    RunStatus.completed: {RunStatus.running, RunStatus.pending},
    RunStatus.failed: {RunStatus.running, RunStatus.pending},
}
REPORT_KEYS = ("verification", "mutation", "evidence")


def _sha(s: Optional[str]) -> Optional[str]:
    return hashlib.sha256(s.encode()).hexdigest() if s is not None else None


def _get(conn, run_id: int) -> dict:
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "run not found")
    return db.row_to_dict(row)


def _set(conn, run_id: int, fields: dict) -> None:
    for k, v in fields.items():
        if k in db.JSON_COLS and v is not None:
            v = json.dumps(v, default=str)
        conn.execute(f"UPDATE runs SET {k} = ? WHERE id = ?", (v, run_id))  # k from known fields only


def _queued(message: str) -> dict:
    return {"stage": "queued", "completed": None, "total": None, "message": message,
            "updated_at": db.now()}


def _invalidate(conn, run_id: int, message: str) -> None:
    _set(conn, run_id, {"verification": None, "mutation": None, "evidence": None,
                        "status": RunStatus.pending.value, "progress": _queued(message)})


@router.post("", response_model=Run, status_code=201)
def create_run(body: RunCreate, background: BackgroundTasks):
    d = body.model_dump(mode="json")
    with db.connect() as c:
        cur = c.execute(
            "INSERT INTO runs (name, cobol_source, python_source, business_rules, test_cases, "
            "unsupported_constructs, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (d["name"], d["cobol_source"], d["python_source"],
             *(json.dumps(d[k]) if d[k] is not None else None
               for k in ("business_rules", "test_cases", "unsupported_constructs")),
             db.now()))
        run_id = cur.lastrowid
        # Background tasks run after the response, so the run is committed before the pipeline reads it.
        if body.test_cases and pipeline_hooks.request_initial(run_id, background) == "queued":
            _set(c, run_id, {"progress": _queued("Waiting for the verification pipeline")})
        return _get(c, run_id)


@router.get("", response_model=list[Run])
def list_runs():
    with db.connect() as c:
        return [db.row_to_dict(r) for r in c.execute("SELECT * FROM runs ORDER BY id DESC")]


@router.get("/{run_id}", response_model=Run)
def get_run(run_id: int):
    with db.connect() as c:
        return _get(c, run_id)


def apply_update(run_id: int, body: RunResultsUpdate,
                 guard: Optional[Callable[[dict], None]] = None) -> tuple[dict, bool]:
    """The one code path that stores results, for PATCH and for the pipeline's RunStore.
    `guard` may refuse the write by raising; it sees the stored run inside the transaction.
    Returns the stored run, and whether a candidate edit made its reports stale."""
    fields = body.model_dump(mode="json", exclude_unset=True)
    for k in REPORT_KEYS:
        if k in fields:
            try:
                fields[k] = validate_versioned(k, fields[k])
            except (ValidationError, ValueError) as e:
                raise HTTPException(422, f"invalid {k} report: {e}")
    if "progress" in fields and fields["progress"] is not None:
        fields["progress"]["updated_at"] = db.now()

    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")  # check and write under one lock; the pipeline writes too
        cur = _get(c, run_id)
        if guard:
            guard(cur)
        old = RunStatus(cur["status"])
        if "status" in fields:
            new = RunStatus(fields["status"])
            if new != old and new not in ALLOWED[old]:
                raise HTTPException(409, f"invalid status transition {old.value} -> {new.value}")
        edited = ("python_source" in fields and fields["python_source"] != cur["python_source"]
                  and old != RunStatus.running and not any(k in fields for k in REPORT_KEYS))
        _set(c, run_id, fields)
        if edited:
            _invalidate(c, run_id, "Python candidate changed; previous reports cleared")
        return _get(c, run_id), edited


@router.patch("/{run_id}", response_model=Run)
def update_results(run_id: int, body: RunResultsUpdate, background: BackgroundTasks):
    """Store pipeline output. v1 reports (schema_version "1") are validated strictly.

    If python_source changes while the run is NOT running and the same request does
    not carry new reports, the old reports are stale: they are cleared, the run goes
    back to pending, and reverification is requested.
    """
    result, edited = apply_update(run_id, body)
    if edited:
        pipeline_hooks.request_reverify(run_id, background)
    return result


@router.post("/{run_id}/candidate")
def edit_candidate(run_id: int, body: CandidateEdit, background: BackgroundTasks):
    """Human Edit action: replace the Python candidate, clear stale evidence,
    record the edit as a needs_changes review, and request reverification."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")  # the pipeline must not claim the run between check and write
        cur = _get(c, run_id)
        if cur["status"] == RunStatus.running.value:
            raise HTTPException(409, "cannot edit the candidate while the run is running")
        _set(c, run_id, {"python_source": body.python_source})
        _invalidate(c, run_id, f"Candidate edited by {body.editor}; reverification required")
        c.execute(
            "INSERT INTO reviews (run_id, reviewer, decision, comment, target, created_at) "
            "VALUES (?, ?, 'needs_changes', ?, 'candidate', ?)",
            (run_id, body.editor, body.comment or "Edited Python candidate", db.now()))
        run = _get(c, run_id)
    status = pipeline_hooks.request_reverify(run_id, background)
    return {"run": Run.model_validate(run).model_dump(mode="json"), "reverification": status}


@router.get("/{run_id}/progress")
def get_progress(run_id: int):
    with db.connect() as c:
        r = _get(c, run_id)
    return {"run_id": run_id, "status": r["status"], "progress": r["progress"]}


def _evidence_view(r: dict) -> dict:
    cand = _sha(r["python_source"])
    stale = []
    for k in REPORT_KEYS:
        rep = r.get(k)
        if isinstance(rep, dict) and rep.get("candidate_sha256") and rep["candidate_sha256"] != cand:
            stale.append(f"{k} was produced for a different candidate")
    modes = sorted({rep["execution_mode"] for k in REPORT_KEYS
                    if isinstance((rep := r.get(k)), dict) and "execution_mode" in rep})
    return {"run_id": r["id"], "status": r["status"], "candidate_sha256": cand,
            "evidence": r["evidence"], "verification": r["verification"], "mutation": r["mutation"],
            "execution_modes": modes, "stale": bool(stale), "stale_reasons": stale}


@router.get("/{run_id}/evidence")
def get_evidence(run_id: int):
    with db.connect() as c:
        return _evidence_view(_get(c, run_id))


@router.get("/{run_id}/export")
def export_run(run_id: int):
    """Downloadable JSON record: run, reports, staleness, and all human reviews."""
    with db.connect() as c:
        r = _get(c, run_id)
        reviews = [dict(x) for x in c.execute(
            "SELECT * FROM reviews WHERE run_id = ? ORDER BY id", (run_id,))]
    view = _evidence_view(r)
    doc = {
        "export_schema_version": "1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "notice": ("Reports marked execution_mode='mock' were NOT produced by real sandbox execution."
                   if "mock" in view["execution_modes"] else None),
        "run": Run.model_validate(r).model_dump(mode="json"),
        "evidence_view": view,
        "reviews": reviews,
        "latest_human_decision": reviews[-1]["decision"] if reviews else None,
    }
    return JSONResponse(doc, headers={
        "Content-Disposition": f'attachment; filename="verishift-run-{run_id}.json"'})


@router.post("/{run_id}/reviews", response_model=Review, status_code=201)
def add_review(run_id: int, body: ReviewCreate):
    """Record a human decision. An `approve` is refused (409) while the run is running or
    when any stored report was produced for a different candidate (stale evidence).
    reject / needs_changes are always accepted."""
    with db.connect() as c:
        r = _get(c, run_id)
        if body.decision == ReviewDecision.approve:
            if r["status"] == RunStatus.running.value:
                raise HTTPException(409, "cannot approve while the run is running")
            view = _evidence_view(r)
            if view["stale"]:
                raise HTTPException(409, "cannot approve stale evidence: " + "; ".join(view["stale_reasons"])
                                    + ". Reverify the current candidate first.")
        cur = c.execute(
            "INSERT INTO reviews (run_id, reviewer, decision, comment, target, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, body.reviewer, body.decision.value, body.comment, body.target, db.now()))
        return dict(c.execute("SELECT * FROM reviews WHERE id = ?", (cur.lastrowid,)).fetchone())


@router.get("/{run_id}/reviews", response_model=list[Review])
def list_reviews(run_id: int):
    with db.connect() as c:
        _get(c, run_id)
        return [dict(r) for r in c.execute(
            "SELECT * FROM reviews WHERE run_id = ? ORDER BY id", (run_id,))]
