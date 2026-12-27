"""Candidate version history and the binding of human decisions to what was reviewed."""
import hashlib
import json
from typing import Optional

from . import db
from .pipeline.review import build_review_report, test_suite_sha256
from .reports import EvidenceReport
from .schemas import Run, RunStatus, TestCase

# Reviews with this target are written by the server when inputs change, never by people.
SYSTEM_TARGET = "system:inputs-changed"


def sha(source: Optional[str]) -> Optional[str]:
    return hashlib.sha256(source.encode("utf-8")).hexdigest() if source is not None else None


def suite_sha(cases: Optional[list]) -> str:
    return test_suite_sha256([TestCase.model_validate(c) for c in cases or []])


# Everything an approval rests on. Changing any of it breaks the seal.
_SEALED = ("id", "cobol_source", "python_source", "test_cases", "status", "evidence", "verification", "mutation")


def evidence_seal(run: dict) -> str:
    """Fingerprint of a run as this server's pipeline published it. It is kept in a column no request
    can write, so reports that arrived through the API never carry a valid one."""
    state = [run.get(key) for key in _SEALED]
    return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def evidence_revision(run: dict) -> Optional[str]:
    """Names one publication of evidence: a later run of the same inputs gets another one."""
    if run.get("evidence") is None:
        return None
    return hashlib.sha256(f"{evidence_seal(run)}:{run.get('evidence_generation') or 0}".encode()).hexdigest()


def server_generated(run: dict) -> bool:
    """Whether the stored evidence is exactly what this server's pipeline published. It says who made
    the evidence, not that verification succeeded."""
    return run.get("evidence") is not None and run.get("evidence_seal") == evidence_seal(run)


def evidence_trust(run: dict) -> dict:
    blockers = approval_blockers(run)
    return {"server_generated": server_generated(run), "approval_eligible": not blockers,
            "approval_blockers": blockers, "evidence_revision": evidence_revision(run)}


def approval_blockers(run: dict) -> list[str]:
    """Why this run, as stored now, cannot be approved; empty when it can. Mutation survivors are a
    testing gap rather than a shown defect, so no mutation score is required."""
    if run["status"] != RunStatus.completed.value:
        return [f"the run is {run['status']}, not completed"]
    try:
        report = build_review_report(Run.model_validate(run))
        evidence = EvidenceReport.model_validate(run["evidence"]) if run["evidence"] is not None else None
    except ValueError:
        return ["The stored evidence is not a valid report."]
    blockers = list(report["issues"])
    if not server_generated(run):
        blockers.append("Evidence was not produced by this server's verification pipeline, or has changed "
                        "since; verify again.")
    if evidence is None:
        return blockers
    verified = evidence.verification
    if verified is not None:
        if not verified.total or verified.matched != verified.total:
            blockers.append(f"Not every test case matched: {verified.mismatched} mismatched and "
                            f"{verified.errored} errored of {verified.total}.")
        modes = {evidence.execution_mode, verified.execution_mode,
                 *(r.execution_mode for case in verified.cases for r in (case.cobol, case.python))}
        if modes != {"docker"}:
            blockers.append("Results were simulated or mocked; real sandbox execution is required.")
    # A generated case on which the candidate differed is not kept in the suite, only recorded here.
    if any(note.startswith("candidate_defect") for note in evidence.limitations):
        blockers.append("A generated test showed the candidate behaving differently from COBOL.")
    return blockers


def record_version(conn, run_id: int, source: str, origin: str) -> None:
    """Call BEFORE runs.python_source is overwritten, in the same transaction. A new version is
    recorded only when the content changes; the replaced text of a pre-v2 run is kept first."""
    run = conn.execute("SELECT python_source FROM runs WHERE id = ?", (run_id,)).fetchone()
    last = conn.execute("SELECT version, candidate_sha256 FROM target_versions WHERE run_id = ? "
                        "ORDER BY version DESC LIMIT 1", (run_id,)).fetchone()
    version = last["version"] if last else 0
    latest = last["candidate_sha256"] if last else None

    def add(text: str, how: str):
        nonlocal version, latest
        version, latest = version + 1, sha(text)
        conn.execute("INSERT INTO target_versions (run_id, version, candidate_sha256, python_source, origin, "
                     "created_at) VALUES (?, ?, ?, ?, ?, ?)", (run_id, version, latest, text, how, db.now()))
        conn.execute("UPDATE runs SET candidate_version = ? WHERE id = ?", (version, run_id))

    if last is None and run["python_source"] is not None and run["python_source"] != source:
        add(run["python_source"], "earlier")
    if latest != sha(source):
        add(source, origin)


def add_review(conn, run_id: int, reviewer: str, decision: str, comment: str, target: Optional[str]) -> int:
    """Insert a decision bound to the candidate, suite and snapshot it was made about."""
    from .provenance import verification_state  # provenance imports this module

    run = db.row_to_dict(conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
    cur = conn.execute(
        "INSERT INTO reviews (run_id, reviewer, decision, comment, target, created_at, candidate_sha256, "
        "suite_sha256, candidate_version, snapshot_id, evidence_revision, verification_state) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (run_id, reviewer, decision, comment, target, db.now(), sha(run["python_source"]),
         suite_sha(run["test_cases"]), run["candidate_version"], run["snapshot_id"], evidence_revision(run),
         verification_state(run)))
    return cur.lastrowid


def current_decision(reviews: list[dict], run: dict) -> Optional[str]:
    """The newest decision since inputs last changed. An approval is current only while the run could
    still be approved, and only for the candidate and suite it was made about."""
    latest = None
    for review in reviews:
        latest = None if review["target"] == SYSTEM_TARGET else review
    if latest is None:
        return None
    if latest["decision"] == "approve":
        bound_elsewhere = latest.get("candidate_sha256") is not None and (
            latest["candidate_sha256"] != sha(run["python_source"])
            or latest["suite_sha256"] != suite_sha(run["test_cases"]))
        inspected = latest.get("evidence_revision")
        # a decision from before revisions were kept holds only while nothing has been published since
        replaced = (inspected != evidence_revision(run) if inspected
                    else run.get("evidence_generation") is not None)
        if bound_elsewhere or replaced or approval_blockers(run):
            return None
    return latest["decision"]
