"""Candidate version history and the binding of human decisions to what was reviewed."""
import hashlib
import json
from typing import Optional

from . import db
from .pipeline.review import test_suite_sha256
from .schemas import TestCase

# Reviews with this target are written by the server when inputs change, never by people.
SYSTEM_TARGET = "system:inputs-changed"


def sha(source: Optional[str]) -> Optional[str]:
    return hashlib.sha256(source.encode("utf-8")).hexdigest() if source is not None else None


def suite_sha(cases: Optional[list]) -> str:
    return test_suite_sha256([TestCase.model_validate(c) for c in cases or []])


def evidence_sha(evidence: Optional[dict]) -> Optional[str]:
    return None if evidence is None else sha(json.dumps(evidence, sort_keys=True, separators=(",", ":")))


def attested(run: dict) -> bool:
    """True when the stored evidence is byte for byte what this server's pipeline wrote."""
    digest = evidence_sha(run.get("evidence"))
    return digest is not None and digest == run.get("attested_evidence_sha256")


def approved_evidence(reviews: list[dict], run: dict) -> bool:
    """True when the current decision is an approve made about exactly this evidence. Approvals
    recorded before the binding existed stay visible but do not count here."""
    return (current_decision(reviews, run) == "approve" and run.get("evidence") is not None
            and reviews[-1].get("evidence_sha256") == evidence_sha(run["evidence"]))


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
        "suite_sha256, candidate_version, snapshot_id, evidence_sha256, verification_state) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (run_id, reviewer, decision, comment, target, db.now(), sha(run["python_source"]),
         suite_sha(run["test_cases"]), run["candidate_version"], run["snapshot_id"],
         evidence_sha(run["evidence"]), verification_state(run)))
    return cur.lastrowid


def current_decision(reviews: list[dict], run: dict) -> Optional[str]:
    """The newest decision since inputs last changed. An approval bound to another candidate,
    suite or evidence revision is not current. Rows from before v2 carry no binding and keep their old meaning."""
    latest = None
    for review in reviews:
        latest = None if review["target"] == SYSTEM_TARGET else review
    if latest is None:
        return None
    if (latest["decision"] == "approve" and latest.get("candidate_sha256") is not None
            and (latest["candidate_sha256"] != sha(run["python_source"])
                 or latest["suite_sha256"] != suite_sha(run["test_cases"])
                 or latest.get("evidence_sha256") not in (None, evidence_sha(run.get("evidence"))))):
        return None
    return latest["decision"]
