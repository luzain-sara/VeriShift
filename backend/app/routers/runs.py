import json
from datetime import datetime, timezone
from typing import Annotated, Callable, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Path, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from .. import cancellation, usage_store, db, governance, pipeline_hooks
from ..encodable import has_unencodable
from ..errors import api_error
from ..governance import SYSTEM_TARGET
from ..projects import store as project_store
from ..projects.dependencies import resolve_module
from ..pipeline.verification import without_ambiguous_matches
from ..reports import VerificationReport
from ..source_files import manifest
from ..provenance import build_provenance, execution_summary, verification_state
from ..reports import validate_versioned
from ..schemas import ReviewCreate, ReviewDecision, RunCreate, RunResultsUpdate, RunStatus, TestCase
from ..schemas_v2 import CandidateEdit, Review, Run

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
INPUT_KEYS = ("python_source", "test_cases")
MAX_SOURCE = 500_000  # the same limit as POST /api/execute
MAX_CASES = 500
# SQLite stores 64-bit integers; a larger id would raise OverflowError (a 500) instead of a 404.
RunId = Annotated[int, Path(ge=1, le=2**63 - 1)]
PROJECT_REFS = ("project_id", "snapshot_id", "module_path")


def _check_cases(cases: Optional[list[TestCase]]) -> Optional[list[TestCase]]:
    if cases is not None:
        if len(cases) > MAX_CASES:
            raise ValueError(f"at most {MAX_CASES} test cases")
        ids = [c.id for c in cases]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate test case ids: {', '.join(dupes)}")
    return cases


def _check_source(v: Optional[str]) -> Optional[str]:
    if v is not None and len(v) > MAX_SOURCE:
        raise ValueError(f"at most {MAX_SOURCE} characters")
    return v


class NewRun(RunCreate):
    """POST /api/runs input. The rules live here, not on RunCreate, because Run inherits RunCreate
    and stored rows that predate them must stay readable.

    Send either cobol_source, or project_id + snapshot_id + module_path: the server then takes the
    source from that immutable snapshot, with its copybooks expanded."""
    cobol_source: Optional[str] = None
    project_id: Optional[int] = Field(default=None, ge=1, le=project_store.MAX_ID)
    snapshot_id: Optional[int] = Field(default=None, ge=1, le=project_store.MAX_ID)
    module_path: Optional[str] = None
    submitted_from: Optional[Literal["studio", "github", "vscode"]] = Field(
        default=None, description="which client created the run; recorded as reported, not verified")

    @model_validator(mode="after")
    def _one_source(self):
        refs = [getattr(self, k) is not None for k in PROJECT_REFS]
        if any(refs):
            if not all(refs):
                raise ValueError("project_id, snapshot_id and module_path must be given together")
            if self.cobol_source is not None:
                raise ValueError("cobol_source cannot be combined with a project snapshot")
        elif self.cobol_source is None:
            raise ValueError("cobol_source is required unless a project snapshot module is referenced")
        return self

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("name must not be empty")
        if len(v) > 200:
            raise ValueError("at most 200 characters")
        return v

    @field_validator("cobol_source")
    @classmethod
    def _cobol(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not v.strip():
            raise ValueError("COBOL source must not be empty")
        return _check_source(v)

    _python = field_validator("python_source")(classmethod(lambda cls, v: _check_source(v)))
    _cases = field_validator("test_cases")(classmethod(lambda cls, v: _check_cases(v)))


class ResultsPatch(RunResultsUpdate):
    """PATCH /api/runs/{id} input: the same fields, checked like a new run."""
    _python = field_validator("python_source")(classmethod(lambda cls, v: _check_source(v)))
    _cases = field_validator("test_cases")(classmethod(lambda cls, v: _check_cases(v)))

    @field_validator("status")
    @classmethod
    def _status(cls, v):
        if v is None:
            raise ValueError("status cannot be null; leave it out to keep the current status")
        return v


class ReviewInput(ReviewCreate):
    expected_evidence_revision: Optional[str] = Field(
        default=None,
        description="Required to approve: trust.evidence_revision of the evidence that was inspected. When "
                    "given, any decision is refused if the evidence has been replaced.")
    expected_candidate_sha256: Optional[str] = Field(
        default=None,
        description="Required to approve: SHA-256 (UTF-8, lowercase hex) of the Python candidate that was "
                    "inspected. Optional for reject and needs_changes. When given, any decision is refused if "
                    "the candidate is no longer this one.")

    @field_validator("target")
    @classmethod
    def _target(cls, v):
        if v is not None and v.startswith("system:"):
            raise ValueError("targets starting with 'system:' are reserved for the server")
        return v


def _get(conn, run_id: int) -> dict:
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "run not found")
    return db.row_to_dict(row)


def get_run_v2(conn, run_id: int) -> dict:
    """For the v2 routes, whose errors carry a code; v1 routes keep their string detail."""
    try:
        return _get(conn, run_id)
    except HTTPException:
        raise api_error(404, "run_not_found", "run not found") from None


def _set(conn, run_id: int, fields: dict, *, origin: str = "update") -> None:
    if fields.keys() & {"status", *INPUT_KEYS, *REPORT_KEYS}:  # only apply_update may seal it again
        conn.execute("UPDATE runs SET evidence_seal = NULL WHERE id = ?", (run_id,))
    if fields.get("python_source") is not None:
        governance.record_version(conn, run_id, fields["python_source"], origin)
    for k, v in fields.items():
        if k in db.JSON_COLS and v is not None:
            v = json.dumps(v, default=str)
        conn.execute(f"UPDATE runs SET {k} = ? WHERE id = ?", (v, run_id))  # k from known fields only


def _shown_verification(report) -> tuple[Optional[dict], list[str]]:
    """A stored report as it may be displayed. The stored one is never rewritten."""
    if not isinstance(report, dict) or report.get("schema_version") != "1":
        return report, []
    try:
        shown, changed = without_ambiguous_matches(VerificationReport.model_validate(report))
    except ValidationError:
        return report, []
    return (shown.model_dump(mode="json"), changed) if changed else (report, [])


def _shown(row: dict) -> dict:
    out = dict(row)
    out["verification"], changed = _shown_verification(row.get("verification"))
    evidence = row.get("evidence")
    if isinstance(evidence, dict):
        nested, inner = _shown_verification(evidence.get("verification"))
        if inner:
            notes = [f"Test {case}: recorded as match, shown as unavailable: its output contains replacement "
                     "characters and the original bytes were not recorded." for case in inner]
            out["evidence"] = evidence | {"verification": nested,
                                          "limitations": [*evidence.get("limitations", []), *notes]}
    return out


def _detail(conn, row: dict) -> dict:
    """A single run as a response: trust is judged on the stored row, then the reports are prepared."""
    return _shown(row) | {"trust": governance.evidence_trust(row), "source_files": manifest(conn, row)}


def _queued(message: str) -> dict:
    return {"stage": "queued", "completed": None, "total": None, "message": message,
            "updated_at": db.now()}


def _invalidate(conn, run_id: int, message: str) -> None:
    conn.execute("UPDATE runs SET queued_action = NULL WHERE id = ?", (run_id,))
    _set(conn, run_id, {"verification": None, "mutation": None, "evidence": None,
                        "status": RunStatus.pending.value, "progress": _queued(message)})


def awaiting_tests(run: dict) -> bool:
    """Translated without being verified and still without tests. Read this before the run is changed."""
    return not run["test_cases"] and (run["progress"] or {}).get("stage") == "translated"


def keep_translated(run_id: int) -> str:
    """A changed candidate of such a run stays translated and unverified, rather than being queued for a
    verification it cannot have and then marked failed."""
    with db.connect() as c:
        _set(c, run_id, {"progress": {"stage": "translated", "completed": None, "total": None,
                                      "message": "Candidate changed. Add test cases and run verification.",
                                      "updated_at": db.now()}})
    return "no_tests"


def _mark_inputs_changed(conn, run_id: int, message: str) -> None:
    """Earlier decisions were made about other inputs. Recorded as a review row so the history
    shows where they stopped applying; the export's latest_human_decision starts again after it."""
    conn.execute(
        "INSERT INTO reviews (run_id, reviewer, decision, comment, target, created_at) "
        "VALUES (?, 'verishift', 'needs_changes', ?, ?, ?)", (run_id, message, SYSTEM_TARGET, db.now()))


def _check_expected(run: dict, expected: Optional[str]) -> None:
    if expected is not None and expected != governance.sha(run["python_source"]):
        raise HTTPException(409, "stale: the Python candidate changed since it was read; reload the run")


def _suite(cases) -> Optional[list]:
    """Test cases in one canonical JSON form, so stored and new lists compare by content."""
    return None if cases is None else [TestCase.model_validate(c).model_dump(mode="json") for c in cases]


@router.post("", response_model=Run, status_code=201)
def create_run(body: NewRun, background: BackgroundTasks):
    d = body.model_dump(mode="json")
    source_map = None
    with db.connect() as c:
        if d["project_id"] is not None:
            d["cobol_source"], source_map = _module_source(c, d["project_id"], d["snapshot_id"], d["module_path"])
        cur = c.execute(
            "INSERT INTO runs (name, cobol_source, business_rules, test_cases, unsupported_constructs, "
            "created_at, project_id, snapshot_id, module_path, source_map, submitted_from) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (d["name"], d["cobol_source"],
             *(json.dumps(d[k]) if d[k] is not None else None
               for k in ("business_rules", "test_cases", "unsupported_constructs")),
             db.now(), d["project_id"], d["snapshot_id"], d["module_path"],
             json.dumps(source_map) if source_map is not None else None, d["submitted_from"]))
        run_id = cur.lastrowid
        if d["python_source"] is not None:
            _set(c, run_id, {"python_source": d["python_source"]}, origin="supplied")
        # Background tasks run after the response, so the run is committed before the pipeline reads it.
        if body.test_cases and pipeline_hooks.request_initial(run_id, background) == "queued":
            _set(c, run_id, {"progress": _queued("Waiting for the verification pipeline")})
        return _detail(c, _get(c, run_id))


def _module_source(conn, project_id: int, snapshot_id: int, module_path: str) -> tuple[str, list]:
    """The expanded source of one snapshot module, or a structured refusal."""
    snapshot = project_store.get_snapshot(conn, project_id, snapshot_id)
    contents = project_store.file_contents(conn, snapshot["id"])
    if module_path not in contents:
        raise api_error(404, "file_not_found", "no such file in this snapshot")
    resolved = resolve_module(contents, module_path)
    if not resolved["supported"]:
        raise api_error(422, "unsupported_dependency", "the module cannot be modernized; no run was created",
                        issues=resolved["issues"])
    return resolved["source"], resolved["source_map"]


def list_runs() -> list[dict]:
    with db.connect() as c:
        return [db.row_to_dict(r) for r in c.execute("SELECT * FROM runs ORDER BY id DESC")]


@router.get("", response_model=list[Run], name="list_runs", operation_id="list_runs_api_runs_get")
def list_runs_page(response: Response,
                   limit: Annotated[Optional[int], Query(ge=1, le=200)] = None,
                   offset: Annotated[int, Query(ge=0, le=2**31)] = 0):
    """Newest first. Without `limit`, every run (as before). X-Total-Count is the number of runs."""
    with db.connect() as c:
        response.headers["X-Total-Count"] = str(c.execute("SELECT count(*) FROM runs").fetchone()[0])
        rows = c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ? OFFSET ?",
                         (-1 if limit is None else limit, offset))
        return [_shown(db.row_to_dict(r)) for r in rows]


def get_run(run_id: int) -> dict:
    """The stored run, unchanged: what the pipeline reads."""
    with db.connect() as c:
        return _get(c, run_id)


@router.get("/{run_id}", response_model=Run, name="get_run", operation_id="get_run_api_runs__run_id__get")
def read_run(run_id: RunId):
    with db.connect() as c:
        return _detail(c, _get(c, run_id))


def apply_update(run_id: int, body: RunResultsUpdate,
                 guard: Optional[Callable[[dict], None]] = None, *, internal: bool = False,
                 alongside: Optional[Callable] = None) -> tuple[dict, bool]:
    """The one code path that stores results, for PATCH and for the pipeline's RunStore.
    `guard` may refuse the write by raising; it sees the stored run inside the transaction.
    `internal` marks the pipeline's own writes: only external writes are refused while the run is
    running, and only they make reports stale. `alongside(conn, stored_run)` writes related rows that
    must become visible together with this update. Returns the stored run, and whether it must be
    verified again."""
    fields = body.model_dump(mode="json", exclude_unset=True)
    for k in REPORT_KEYS:
        if k in fields:
            try:
                fields[k] = validate_versioned(k, fields[k])
            except (ValidationError, ValueError) as e:
                raise HTTPException(422, f"invalid {k} report: {e}")
    if "progress" in fields and fields["progress"] is not None:
        fields["progress"]["updated_at"] = db.now()
    if has_unencodable(fields):
        raise HTTPException(422, "the update contains an unpaired surrogate or a non-finite number")

    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")  # check and write under one lock; the pipeline writes too
        cur = _get(c, run_id)
        if guard:
            guard(cur)
        old = RunStatus(cur["status"])
        if "status" in fields:
            new = RunStatus(fields["status"])
            # the pipeline's translate-only job ends where it began: translated, not yet verified
            handed_back = internal and old == RunStatus.running and new == RunStatus.pending
            if new != old and new not in ALLOWED[old] and not handed_back:
                raise HTTPException(409, f"invalid status transition {old.value} -> {new.value}")
        changed = [k for k in INPUT_KEYS if k in fields and (
            _suite(fields[k]) != _suite(cur[k]) if k == "test_cases" else fields[k] != cur[k])]
        if changed and not internal and old == RunStatus.running:
            raise HTTPException(409, "cannot change the Python candidate or test cases while the run is running; "
                                     "wait for it to finish")
        edited = bool(changed) and not internal and not any(k in fields for k in REPORT_KEYS)
        if not internal:  # resending what is already stored changes nothing, so it must not break the seal
            for k in INPUT_KEYS:
                if k not in changed:
                    fields.pop(k, None)
            if fields.get("status") == old.value:
                del fields["status"]
        overwrites = not internal and bool(fields.keys() & {"status", *INPUT_KEYS, *REPORT_KEYS})
        approved = overwrites and governance.current_decision(
            [dict(x) for x in c.execute("SELECT * FROM reviews WHERE run_id = ? ORDER BY id", (run_id,))],
            cur) == ReviewDecision.approve.value
        _set(c, run_id, fields, origin="pipeline" if internal else "patch")
        if internal and fields.get("evidence") is not None:
            c.execute("UPDATE runs SET evidence_generation = COALESCE(evidence_generation, 0) + 1 WHERE id = ?",
                      (run_id,))
            stored = _get(c, run_id)  # failed publishes too: being genuine is not being approvable
            c.execute("UPDATE runs SET evidence_seal = ? WHERE id = ?", (governance.evidence_seal(stored), run_id))
        if edited:
            what = " and ".join({"python_source": "Python candidate", "test_cases": "test cases"}[k] for k in changed)
            _invalidate(c, run_id, f"{what[0].upper()}{what[1:]} changed; previous reports cleared")
            _mark_inputs_changed(c, run_id, f"{what[0].upper()}{what[1:]} changed; earlier decisions no longer apply")
        elif approved:
            _mark_inputs_changed(c, run_id, "Results were overwritten through the API; the approval no longer applies")
        if alongside:
            alongside(c, _get(c, run_id))
        return _get(c, run_id), edited


@router.patch("/{run_id}", response_model=Run)
def update_results(run_id: RunId, body: ResultsPatch, background: BackgroundTasks):
    """Store results. v1 reports (schema_version "1") are validated strictly.

    python_source or test_cases cannot be changed while the run is running (409). When either
    changes on a run that is not running, and the same request does not carry new reports, the
    old reports are stale: they are cleared, earlier review decisions stop being current, the run
    goes back to pending, and verification is requested (translation first if there is no Python).
    """
    result, edited = apply_update(run_id, body)
    if edited:
        pipeline_hooks.request_reverify(run_id, background)
    with db.connect() as c:
        return _shown(result) | {"trust": governance.evidence_trust(result), "source_files": manifest(c, result)}


@router.post("/{run_id}/candidate")
def edit_candidate(run_id: RunId, body: CandidateEdit, background: BackgroundTasks):
    """Human Edit action: replace the Python candidate, clear stale evidence,
    record the edit as a needs_changes review, and request reverification."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")  # the pipeline must not claim the run between check and write
        cur = _get(c, run_id)
        if cur["status"] == RunStatus.running.value:
            raise HTTPException(409, "cannot edit the candidate while the run is running")
        _check_expected(cur, body.expected_candidate_sha256)
        untested = awaiting_tests(cur)
        _set(c, run_id, {"python_source": body.python_source}, origin="edit")
        _invalidate(c, run_id, f"Candidate edited by {body.editor}; reverification required")
        governance.add_review(c, run_id, body.editor, "needs_changes",
                              body.comment or "Edited Python candidate", "candidate")
    status = keep_translated(run_id) if untested else pipeline_hooks.request_reverify(run_id, background)
    with db.connect() as c:
        run = _detail(c, _get(c, run_id))
    return {"run": Run.model_validate(run).model_dump(mode="json"), "reverification": status}


class ReverifyRequest(BaseModel):
    expected_candidate_sha256: str = Field(..., min_length=64, max_length=64,
                                           description="SHA-256 of the candidate to be verified again")
    test_cases: Optional[list[TestCase]] = Field(
        None, min_length=1, description="replaces the stored tests in the same request; no model is used")


@router.post("/{run_id}/reverify", status_code=202)
def reverify_run(run_id: RunId, body: ReverifyRequest, background: BackgroundTasks):
    """Run the current candidate against the current tests again, without any model. The old reports are
    cleared while it runs; the candidate, its versions and the review history are left as they are."""
    if not pipeline_hooks.can_verify():
        raise api_error(503, "verification_unavailable", "no verification worker is running; nothing was changed")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run = get_run_v2(c, run_id)
        queued = run["status"] == RunStatus.pending.value and (run["progress"] or {}).get("stage") == "queued"
        # an edit made while no model was configured is marked queued but has no job behind it
        if run["status"] == RunStatus.running.value or queued and (
                run["queued_action"] == "verify" or pipeline_hooks.can_reverify()):
            raise api_error(409, "run_not_ready", "the run is already queued or running")
        current = governance.sha(run["python_source"])
        if not (run["python_source"] or "").strip():
            raise api_error(409, "no_candidate", "the run has no Python candidate")
        if current != body.expected_candidate_sha256:
            raise api_error(409, "stale_candidate", "the candidate changed since it was read; reload the run")
        tests = None
        if body.test_cases is not None:
            try:  # the same rules as PATCH
                tests = RunResultsUpdate(test_cases=body.test_cases).model_dump(mode="json")["test_cases"]
            except ValidationError as e:
                raise HTTPException(422, f"invalid test cases: {e}")
            if has_unencodable(tests):
                raise HTTPException(422, "the test cases contain an unpaired surrogate or a non-finite number")
        if not (tests or run["test_cases"]):
            raise api_error(409, "no_tests", "the run has no test cases")
        if c.execute("SELECT 1 FROM repair_proposals WHERE run_id = ? AND status = 'generating'", (run_id,)).fetchone():
            raise api_error(409, "repair_in_progress", "a repair is being generated for this run")
        if tests is not None and _suite(tests) != _suite(run["test_cases"]):
            decided = c.execute("SELECT 1 FROM reviews WHERE run_id = ?", (run_id,)).fetchone()
            _set(c, run_id, {"test_cases": tests}, origin="patch")
            if decided:
                _mark_inputs_changed(c, run_id, "Test cases changed; earlier decisions no longer apply")
        _invalidate(c, run_id, "Re-verification of the current candidate and tests requested")
        c.execute("UPDATE runs SET queued_action = 'verify' WHERE id = ?", (run_id,))
    pipeline_hooks.request_verify(run_id, background)
    return {"run_id": run_id, "candidate_sha256": current, "reverification": "queued"}


class TranslateRequest(BaseModel):
    verify: bool = Field(True, description="false: stop after translating; nothing is executed and no tests are needed")


@router.post("/{run_id}/translate", status_code=202)
def translate_run(run_id: RunId, background: BackgroundTasks, body: Optional[TranslateRequest] = None):
    """Queue translation of this same run: one that was never started, or whose translation failed.
    The source, the test cases, the review history and the recorded AI usage are left as they are."""
    verify = body is None or body.verify
    if not pipeline_hooks.can_translate():
        raise api_error(503, "translation_unavailable",
                        "no translator is configured (GEMINI_MODEL, GEMINI_API_KEY); nothing was changed")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")  # two requests at once must queue one job
        run = get_run_v2(c, run_id)
        queued = run["status"] == RunStatus.pending.value and (run["progress"] or {}).get("stage") == "queued"
        if run["status"] == RunStatus.running.value or queued:
            raise api_error(409, "run_not_ready", "the run is already queued or running")
        if (run["python_source"] or "").strip():
            raise api_error(409, "has_candidate", "the run already has a Python candidate; re-verify it instead")
        if verify and not run["test_cases"]:
            raise api_error(409, "no_tests", "the run has no test cases")
        _invalidate(c, run_id, "Translation requested")
        if not verify:
            c.execute("UPDATE runs SET queued_action = 'translate' WHERE id = ?", (run_id,))
    pipeline_hooks.request_initial(run_id, background)
    return {"run_id": run_id, "translation": "queued"}


class CancelRequest(BaseModel):
    editor: str = Field(min_length=1, max_length=200)


@router.post("/{run_id}/cancel")
def cancel_run(run_id: RunId, body: CancelRequest):
    """Stop a queued or running modernization. A queued run stops at once. A running one stops
    before its next stage or execution; work already in flight finishes first, so poll the run."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run = _get(c, run_id)
        queued = run["status"] == RunStatus.pending.value and (run["progress"] or {}).get("stage") == "queued"
        if not queued and run["status"] != RunStatus.running.value:
            raise api_error(409, "not_cancellable", "only a queued or running run can be cancelled")
        cancellation.request(run_id)
        if queued:
            _set(c, run_id, {"status": RunStatus.failed.value, "progress": {
                "stage": "cancelled", "message": f"Cancelled by {body.editor} before it started.",
                "updated_at": db.now()}})
    return {"run_id": run_id, "state": "cancelled" if queued else "cancel_requested"}


@router.get("/{run_id}/progress")
def get_progress(run_id: RunId):
    with db.connect() as c:
        r = _get(c, run_id)
    return {"run_id": run_id, "status": r["status"], "progress": r["progress"]}


def _reviews(conn, run_id: int) -> list[dict]:
    return [dict(x) for x in conn.execute("SELECT * FROM reviews WHERE run_id = ? ORDER BY id", (run_id,))]


def _evidence_view(r: dict, reviews: list[dict]) -> dict:
    cand = governance.sha(r["python_source"])
    stale = []
    for k in REPORT_KEYS:
        rep = r.get(k)
        if isinstance(rep, dict) and rep.get("candidate_sha256") and rep["candidate_sha256"] != cand:
            stale.append(f"{k} was produced for a different candidate")
    modes = sorted({rep["execution_mode"] for k in REPORT_KEYS
                    if isinstance((rep := r.get(k)), dict) and "execution_mode" in rep})
    shown = _shown(r)
    state, decision = verification_state(r), governance.current_decision(reviews, r)
    return {"acceptance": {"verification_state": state, "human_decision": decision,
                           "verified_acceptance": state == "verified" and decision == "approve"},
            "run_id": r["id"], "status": r["status"], "candidate_sha256": cand,
            "evidence": shown["evidence"], "verification": shown["verification"], "mutation": r["mutation"],
            "execution_modes": modes, "execution": execution_summary(r), "trust": governance.evidence_trust(r),
            "stale": bool(stale), "stale_reasons": stale}


def _execution_notice(view: dict) -> str | None:
    execution, notes = view["execution"], []
    if view["evidence"] is not None and not view["trust"]["server_generated"]:
        notes.append("This evidence does not carry this server's verification seal: it is not trusted execution "
                     "evidence and cannot support an approval.")
    if "mock" in view["execution_modes"]:
        notes.append("Reports marked execution_mode='mock' were NOT produced by real sandbox execution.")
    if view["trust"]["server_generated"] and execution["configured_mode"] and execution["coverage"] == "none":
        notes.append("No program was executed. execution_mode values name the configured sandbox "
                     "and are not evidence of execution.")
    elif execution["coverage"] == "partial":
        notes.append(f"Execution was incomplete: {execution['cases_executed']} of {execution['cases_total']} "
                     "cases ran on both sides.")
    return " ".join(notes) or None


@router.get("/{run_id}/evidence")
def get_evidence(run_id: RunId):
    with db.connect() as c:
        return _evidence_view(_get(c, run_id), _reviews(c, run_id))


@router.get("/{run_id}/export")
def export_run(run_id: RunId):
    """Downloadable JSON record: run, reports, staleness, and all human reviews."""
    usage_store.replay()
    usage_status = usage_store.status(run_id)  # before the read: a concurrent replay cannot overclaim
    with db.connect() as c:
        r = _get(c, run_id)
        reviews = _reviews(c, run_id)
        provenance = build_provenance(c, r)
        ai_usage = usage_store.listing(c, run_id)
        detail = _detail(c, r)
    view = _evidence_view(r, reviews)
    # The saved file must keep this, and the published export schema has no field of its own for it.
    provenance["limitations"] = [*provenance["limitations"], f"AI usage status at export: {usage_status}. "
                                 "Missing usage does not mean zero tokens or zero cost."]
    doc = {
        "export_schema_version": "1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "notice": _execution_notice(view),
        "run": Run.model_validate(detail).model_dump(mode="json"),
        "evidence_view": view,
        "reviews": reviews,
        # Only decisions made since the inputs last changed are current.
        "latest_human_decision": governance.current_decision(reviews, r),
        "provenance": provenance,
        "ai_usage": ai_usage,
    }
    return JSONResponse(doc, headers={
        "Content-Disposition": f'attachment; filename="verishift-run-{run_id}.json"',
        "X-AI-Usage-Status": usage_status})


@router.post("/{run_id}/reviews", response_model=Review, status_code=201)
def add_review(run_id: RunId, body: ReviewInput):
    """Record a human decision. An `approve` needs expected_candidate_sha256 (422 without it) and is
    refused (409) unless it names the current candidate and the evidence view's trust.approval_eligible
    is true. The checks and the insert share one transaction. reject / needs_changes need no hash."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")  # the run cannot change between the check and the insert
        r = _get(c, run_id)
        if body.decision == ReviewDecision.approve and body.expected_candidate_sha256 is None:
            raise HTTPException(422, "cannot approve: expected_candidate_sha256 is required; send the SHA-256 "
                                     "of the candidate that was reviewed")
        _check_expected(r, body.expected_candidate_sha256)
        if (body.expected_evidence_revision is not None
                and body.expected_evidence_revision != governance.evidence_revision(r)):
            raise HTTPException(409, "stale: the verification evidence changed since it was read; reload the run")
        if body.decision == ReviewDecision.approve:
            blockers = governance.approval_blockers(r)
            if blockers:
                raise HTTPException(409, "cannot approve: the run is not ready for review (" + "; ".join(blockers) + ")")
            if body.expected_evidence_revision is None:
                raise HTTPException(422, "cannot approve: expected_evidence_revision is required; send "
                                         "trust.evidence_revision of the evidence that was reviewed")
        review_id = governance.add_review(c, run_id, body.reviewer, body.decision.value, body.comment, body.target)
        return dict(c.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone())


@router.get("/{run_id}/reviews", response_model=list[Review])
def list_reviews(run_id: RunId):
    with db.connect() as c:
        _get(c, run_id)
        return [dict(r) for r in c.execute(
            "SELECT * FROM reviews WHERE run_id = ? ORDER BY id", (run_id,))]
