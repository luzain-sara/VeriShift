"""Run lifecycle v1: status transitions, progress, evidence, candidate edits,
typed report validation, export. SQLite + API; no execution."""
import pytest
from app import pipeline_hooks
from app.pipeline_runtime.store import SqliteRunStore
from app.schemas import RunResultsUpdate
from app.samples.sample_reports import SAMPLE_COBOL, SAMPLE_PYTHON, sample_evidence
from tests.conftest import approval


@pytest.fixture(autouse=True)
def _no_hooks():
    pipeline_hooks.clear(); yield; pipeline_hooks.clear()


def mk(client, **extra):
    r = client.post("/api/runs", json={"name": "t", "cobol_source": SAMPLE_COBOL,
                                       "python_source": SAMPLE_PYTHON, **extra})
    assert r.status_code == 201
    return r.json()["id"]


def test_create_with_test_cases_and_unsupported(client):
    rid = mk(client, test_cases=[{"id": "TC1", "stdin": "1\n", "origin": "initial", "rule_ids": ["R1"]}],
             unsupported_constructs=[{"construct": "EXEC SQL", "line": 3}])
    j = client.get(f"/api/runs/{rid}").json()
    assert j["test_cases"][0]["rule_ids"] == ["R1"]
    assert j["unsupported_constructs"][0]["construct"] == "EXEC SQL"


@pytest.mark.parametrize("path,ok", [
    (["running", "completed"], True), (["running", "failed", "running"], True),
    (["completed"], True),                                   # legacy one-shot
    (["running", "pending"], False), (["failed", "completed"], False),
    (["running", "completed", "failed"], False)])
def test_status_transitions(client, path, ok):
    rid = mk(client)
    codes = [client.patch(f"/api/runs/{rid}", json={"status": s}).status_code for s in path]
    assert (codes[-1] == 200) == ok and all(c == 200 for c in codes[:-1])
    if not ok:
        assert codes[-1] == 409


def test_progress_roundtrip(client):
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "running",
                 "progress": {"stage": "mutation_testing", "completed": 3, "total": 10, "message": "M3"}})
    j = client.get(f"/api/runs/{rid}/progress").json()
    assert j["status"] == "running" and j["progress"]["completed"] == 3
    assert j["progress"]["updated_at"]
    assert client.patch(f"/api/runs/{rid}", json={"progress": {"stage": "x", "completed": -1}}).status_code == 422


def test_typed_reports_validated_and_legacy_accepted(client):
    rid = mk(client)
    ev = sample_evidence(rid)
    assert client.patch(f"/api/runs/{rid}", json={"evidence": ev}).status_code == 200
    bad = {**ev["verification"], "matched": 99}
    r = client.patch(f"/api/runs/{rid}", json={"verification": bad})
    assert r.status_code == 422 and "verification" in r.json()["detail"]
    assert client.patch(f"/api/runs/{rid}", json={"verification": {"anything": 1}}).status_code == 200


def test_evidence_view_and_staleness(client):
    rid = mk(client)
    ev = sample_evidence(rid)
    client.patch(f"/api/runs/{rid}", json={"status": "completed", "evidence": ev,
                                           "verification": ev["verification"], "mutation": ev["mutation"]})
    v = client.get(f"/api/runs/{rid}/evidence").json()
    assert v["stale"] is False and v["execution_modes"] == ["mock"]
    assert v["candidate_sha256"] == ev["candidate_sha256"]


def test_patch_source_change_invalidates_when_not_running(client):
    rid = mk(client)
    ev = sample_evidence(rid)
    client.patch(f"/api/runs/{rid}", json={"status": "completed", "evidence": ev})
    r = client.patch(f"/api/runs/{rid}", json={"python_source": "print(2)\n"}).json()
    assert r["evidence"] is None and r["status"] == "pending" and r["progress"]["stage"] == "queued"


def test_only_the_pipeline_may_replace_source_while_running(client):
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "running", "evidence": sample_evidence(rid)})
    assert client.patch(f"/api/runs/{rid}", json={"python_source": "print(3)\n"}).status_code == 409
    SqliteRunStore().update(rid, RunResultsUpdate(python_source="print(3)\n"))  # the pipeline's own write
    r = client.get(f"/api/runs/{rid}").json()
    assert r["status"] == "running" and r["evidence"] is not None
    # ...and the evidence view flags it as stale for the new candidate
    assert client.get(f"/api/runs/{rid}/evidence").json()["stale"] is True


def test_candidate_edit_without_pipeline(client):
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "completed", "evidence": sample_evidence(rid)})
    r = client.post(f"/api/runs/{rid}/candidate", json={"python_source": "print(4)\n", "editor": "rachana"})
    j = r.json()
    assert r.status_code == 200 and j["reverification"] == "no_pipeline_registered"
    assert j["run"]["evidence"] is None and j["run"]["status"] == "pending"
    rv = client.get(f"/api/runs/{rid}/reviews").json()
    assert rv[-1]["decision"] == "needs_changes" and rv[-1]["target"] == "candidate"


def test_candidate_edit_triggers_registered_pipeline(client):
    called = []
    pipeline_hooks.register_reverify(called.append)
    rid = mk(client)
    j = client.post(f"/api/runs/{rid}/candidate", json={"python_source": "x", "editor": "r"}).json()
    assert j["reverification"] == "queued" and called == [rid]


def test_candidate_edit_rejected_while_running(client):
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "running"})
    assert client.post(f"/api/runs/{rid}/candidate",
                       json={"python_source": "x", "editor": "r"}).status_code == 409


def test_export(client):
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "completed", "evidence": sample_evidence(rid)})
    # Sample evidence is not bound to this run's suite, so it is not ready for review: approve is refused.
    assert client.post(f"/api/runs/{rid}/reviews", json=approval(client, rid)).status_code == 409
    client.post(f"/api/runs/{rid}/reviews", json={"reviewer": "r", "decision": "reject"})
    r = client.get(f"/api/runs/{rid}/export")
    assert "attachment" in r.headers["content-disposition"]
    j = r.json()
    assert j["latest_human_decision"] == "reject" and "mock" in j["notice"]
    assert j["run"]["evidence"]["final_decision"] is None


def test_unknown_run_404s(client):
    for path in ("progress", "evidence", "export"):
        assert client.get(f"/api/runs/999/{path}").status_code == 404


def test_evidence_for_other_candidate_is_stale_immediately(client):
    rid = mk(client)
    ev = sample_evidence(rid)
    client.patch(f"/api/runs/{rid}", json={"python_source": "print('different')\n"})
    client.patch(f"/api/runs/{rid}", json={"status": "completed", "evidence": ev,
                                           "verification": ev["verification"]})
    v = client.get(f"/api/runs/{rid}/evidence").json()
    assert v["stale"] is True and len(v["stale_reasons"]) == 2


def test_stale_flag_survives_in_export(client):
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "running", "evidence": sample_evidence(rid)})
    SqliteRunStore().update(rid, RunResultsUpdate(python_source="x = 1\n"))  # the pipeline's own write
    assert client.get(f"/api/runs/{rid}/export").json()["evidence_view"]["stale"] is True
