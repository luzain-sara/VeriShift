"""Project checkpoints and restoring an earlier candidate version.

A checkpoint records which candidate each project run had. Restoring never rewrites history: the old
text becomes a new version, its evidence is cleared and it must be verified and approved again.
Snapshots are immutable and no source repository is ever written to."""
import json

from . import db, governance
from .errors import api_error
from .projects import store
from .provenance import current_evidence, observed_mode
from .routers import runs


def restore_in(conn, run_id: int, version: int, editor: str, expected_sha: str | None, comment: str) -> dict:
    """Make one recorded version current. The caller holds BEGIN IMMEDIATE."""
    run = runs.get_run_v2(conn, run_id)
    if run["status"] == "running":
        raise api_error(409, "run_not_ready", "cannot change the candidate while the run is running",
                        run_id=run_id)
    current = governance.sha(run["python_source"])
    if current != expected_sha:
        raise api_error(409, "stale_candidate", "the candidate changed since it was read; reload the run",
                        run_id=run_id)
    row = conn.execute("SELECT * FROM target_versions WHERE run_id = ? AND version = ?",
                       (run_id, version)).fetchone()
    if row is None:
        raise api_error(404, "version_not_found", "the run has no such candidate version")
    if row["candidate_sha256"] == current:
        raise api_error(409, "already_current", "that version is already the current candidate", run_id=run_id)
    runs._set(conn, run_id, {"python_source": row["python_source"]}, origin="restore")
    runs._invalidate(conn, run_id, f"Version {version} restored by {editor}; reverification required")
    governance.add_review(conn, run_id, editor, "needs_changes",
                          comment or f"Restored candidate version {version}", "candidate")
    conn.execute("UPDATE repair_proposals SET status = 'stale' WHERE run_id = ? AND status = 'proposed'", (run_id,))
    return runs.get_run_v2(conn, run_id)


def _project_runs(conn, project_id: int) -> list[dict]:
    return [db.row_to_dict(r) for r in conn.execute(
        "SELECT * FROM runs WHERE project_id = ? ORDER BY id", (project_id,))]


def create(project_id: int, name: str, created_by: str) -> dict:
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        store.get_project(c, project_id)
        entries = []
        for run in _project_runs(c, project_id):
            if run["python_source"] is not None:
                governance.record_version(c, run["id"], run["python_source"], "checkpoint")  # only if new
                run = runs.get_run_v2(c, run["id"])
            reviews = [dict(r) for r in c.execute("SELECT * FROM reviews WHERE run_id = ? ORDER BY id",
                                                  (run["id"],))]
            evidence = current_evidence(run)
            entries.append({"run_id": run["id"], "module_path": run["module_path"],
                            "snapshot_id": run["snapshot_id"], "candidate_version": run["candidate_version"],
                            "candidate_sha256": governance.sha(run["python_source"]),
                            "suite_sha256": governance.suite_sha(run["test_cases"]),
                            "test_cases": run["test_cases"],
                            "status": run["status"],
                            "execution_mode": observed_mode(run, evidence),
                            "decision": governance.current_decision(reviews, run)})
        if not entries:
            raise api_error(409, "no_runs", "the project has no runs to checkpoint")
        cur = c.execute("INSERT INTO checkpoints (project_id, name, created_by, entries, created_at) "
                        "VALUES (?, ?, ?, ?, ?)", (project_id, name, created_by, json.dumps(entries), db.now()))
        return _view(c, project_id, cur.lastrowid)


def _load(conn, project_id: int, checkpoint_id: int) -> dict:
    store.get_project(conn, project_id)
    row = conn.execute("SELECT * FROM checkpoints WHERE id = ? AND project_id = ?",
                       (checkpoint_id, project_id)).fetchone()
    if row is None:
        raise api_error(404, "checkpoint_not_found", "no such checkpoint in this project")
    return dict(row) | {"entries": json.loads(row["entries"])}


def _view(conn, project_id: int, checkpoint_id: int) -> dict:
    """The checkpoint plus how each run differs from it now."""
    checkpoint = _load(conn, project_id, checkpoint_id)
    current = {r["id"]: r for r in _project_runs(conn, project_id)}
    for entry in checkpoint["entries"]:
        entry["suite_restorable"] = entry.pop("test_cases", None) is not None  # absent in older checkpoints
        run = current.pop(entry["run_id"])
        entry["current_candidate_sha256"] = governance.sha(run["python_source"])
        entry["differs"] = entry["current_candidate_sha256"] != entry["candidate_sha256"]
        entry["suite_changed"] = governance.suite_sha(run["test_cases"]) != entry["suite_sha256"]
    checkpoint["runs_created_since"] = sorted(current)
    return checkpoint


def get(project_id: int, checkpoint_id: int) -> dict:
    with db.connect() as c:
        return _view(c, project_id, checkpoint_id)


def list_all(project_id: int) -> list[dict]:
    with db.connect() as c:
        store.get_project(c, project_id)
        return [dict(r) for r in c.execute(
            "SELECT id, project_id, name, created_by, created_at FROM checkpoints WHERE project_id = ? "
            "ORDER BY id", (project_id,))]


def restore(project_id: int, checkpoint_id: int, editor: str, expected: dict[int, str],
            restore_test_suites: bool = False) -> dict:
    """All runs that differ are restored, or none. Test suites change only when asked for."""
    restored, unchanged, skipped, suites, unavailable = [], [], [], [], []
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")  # any refusal below leaves the whole project as it was
        checkpoint = _view(c, project_id, checkpoint_id)
        saved = {e["run_id"]: e.get("test_cases") for e in _load(c, project_id, checkpoint_id)["entries"]}
        reason = f"Restored checkpoint {checkpoint_id}: {checkpoint['name']}"[:2000]
        for entry in checkpoint["entries"]:
            run_id = entry["run_id"]
            suite = saved[run_id] if restore_test_suites and entry["suite_changed"] else None
            if restore_test_suites and entry["suite_changed"] and suite is None:
                unavailable.append(run_id)
            if entry["differs"] and entry["candidate_sha256"] is None:
                skipped.append({"run_id": run_id, "reason": "it had no candidate at the checkpoint"})
                continue
            if entry["differs"]:
                version = c.execute("SELECT max(version) FROM target_versions WHERE run_id = ? "
                                    "AND candidate_sha256 = ?", (run_id, entry["candidate_sha256"])).fetchone()[0]
                restore_in(c, run_id, version, editor, expected.get(run_id), reason)
                restored.append(run_id)
            elif suite is None:
                unchanged.append(run_id)
            if suite is not None:
                # A candidate restored just above has already been checked against the caller's SHA.
                _restore_suite(c, run_id, suite, editor,
                               entry["candidate_sha256"] if entry["differs"] else expected.get(run_id), reason)
                suites.append(run_id)
    return {"checkpoint_id": checkpoint_id, "restored": restored, "unchanged": unchanged, "skipped": skipped,
            "suites_restored": suites, "suites_unavailable": unavailable,
            "suite_changed": [e["run_id"] for e in checkpoint["entries"] if e["suite_changed"]],
            "runs_created_since": checkpoint["runs_created_since"]}


def _restore_suite(conn, run_id: int, suite: list, editor: str, expected_sha: str | None, comment: str) -> None:
    """The caller holds BEGIN IMMEDIATE. Evidence and approvals for the old suite stop applying."""
    run = runs.get_run_v2(conn, run_id)
    if run["status"] == "running":
        raise api_error(409, "run_not_ready", "cannot change the test cases while the run is running",
                        run_id=run_id)
    if governance.sha(run["python_source"]) != expected_sha:
        raise api_error(409, "stale_candidate", "the candidate changed since it was read; reload the run",
                        run_id=run_id)
    runs._set(conn, run_id, {"test_cases": suite}, origin="restore")
    runs._invalidate(conn, run_id, f"Test suite restored by {editor}; reverification required")
    governance.add_review(conn, run_id, editor, "needs_changes", comment, "candidate")
    conn.execute("UPDATE repair_proposals SET status = 'stale' WHERE run_id = ? AND status = 'proposed'", (run_id,))
