"""API rules approved by Luzain: approval only for ready evidence, changed inputs reverified, no external
input edits while running, 4xx instead of 500, and input validation. SQLite + API; Docker MOCKED
(through ran()) and a fake Gemini client where the pipeline runs."""
import sqlite3

import pytest

from app import db, pipeline_hooks
from app.config import settings
from tests.test_pipeline_runtime import CASES, COBOL, api, create, gemini, wait  # noqa: F401 - fixtures
from tests.conftest import approval

NEW_CASE = {"id": "I90", "stdin": "L001|100.00|5.00|90\nEND\n", "origin": "manual"}
HUGE = 99999999999999999999


def reviews(api, rid, decision):
    return api.post(f"/api/runs/{rid}/reviews", json={"reviewer": "r", "decision": decision, "comment": "c"})


# ---------- 1. approve only completed, review-ready runs ----------

def test_approve_refused_for_a_never_verified_run(client):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X", "python_source": "a=1\n"}).json()["id"]
    r = client.post(f"/api/runs/{rid}/reviews", json=approval(client, rid))
    assert r.status_code == 409 and "not ready" in r.json()["detail"]


def test_approve_refused_for_a_failed_run(client):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X", "python_source": "a=1\n"}).json()["id"]
    client.patch(f"/api/runs/{rid}", json={"status": "failed"})
    assert client.post(f"/api/runs/{rid}/reviews", json=approval(client, rid)).status_code == 409


def test_approve_refused_for_completed_without_versioned_evidence(client):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X", "python_source": "a=1\n"}).json()["id"]
    client.patch(f"/api/runs/{rid}", json={"status": "completed", "verification": {"total": 1}})
    r = client.post(f"/api/runs/{rid}/reviews", json=approval(client, rid))
    assert r.status_code == 409 and "No versioned evidence" in r.json()["detail"]
    for d in ("reject", "needs_changes"):
        assert reviews(client, rid, d).status_code == 201


def test_approve_refused_for_mock_evidence_and_export_says_mock(api):
    rid = wait(api, create(api)["id"])["id"]
    r = api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid))
    assert r.status_code == 409 and "simulated or mocked" in r.json()["detail"]
    j = api.get(f"/api/runs/{rid}/export").json()
    assert j["latest_human_decision"] is None and "mock" in j["notice"].lower()
    assert reviews(api, rid, "reject").status_code == 201


def test_approve_refused_when_the_evidence_no_longer_matches_the_suite(api, docker_mode, settled):
    rid = wait(api, create(api)["id"])["id"]
    settled()  # or the worker may see the rewritten suite and put the run back to pending
    with db.connect() as c:  # a write that bypassed the API: the suite differs from the evidence
        c.execute("UPDATE runs SET test_cases = ? WHERE id = ?", ('[{"id": "other"}]', rid))
    r = api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid))
    assert r.status_code == 409 and "fingerprint" in r.json()["detail"]


# ---------- 2. changed inputs on a finished run are verified again ----------

def test_patching_test_cases_on_a_completed_run_reverifies(api, docker_mode):
    rid = wait(api, create(api)["id"])["id"]
    r = api.patch(f"/api/runs/{rid}", json={"test_cases": CASES + [NEW_CASE]}).json()
    assert r["status"] == "pending" and r["evidence"] is None and r["verification"] is None
    assert r["progress"]["stage"] == "queued"
    run = wait(api, rid)
    assert run["status"] == "completed"
    assert "I90" in {c["test_case_id"] for c in run["evidence"]["verification"]["cases"]}
    assert api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid)).status_code == 201


def test_patching_test_cases_on_a_failed_run_reverifies(client):
    called = []
    pipeline_hooks.register_reverify(called.append)
    try:
        rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X", "python_source": "y"}).json()["id"]
        client.patch(f"/api/runs/{rid}", json={"status": "failed"})
        r = client.patch(f"/api/runs/{rid}", json={"test_cases": [{"id": "a"}]}).json()
        assert r["status"] == "pending" and called == [rid]
    finally:
        pipeline_hooks.unregister(called.append)


def test_identical_test_cases_do_not_reverify(api):
    run = wait(api, create(api)["id"])
    r = api.patch(f"/api/runs/{run['id']}", json={"test_cases": run["test_cases"]}).json()
    assert r["status"] == "completed" and r["evidence"]


def test_a_run_created_without_test_cases_starts_when_they_are_added(api, gemini):
    run = create(api, test_cases=None)
    assert run["status"] == "pending" and run["progress"] is None
    r = api.patch(f"/api/runs/{run['id']}", json={"test_cases": CASES}).json()
    assert r["progress"]["stage"] == "queued"
    done = wait(api, run["id"])
    assert done["status"] == "completed" and done["python_source"] and gemini.requests == 1


# ---------- 3. an earlier approve is not current after a change ----------

def test_earlier_approve_is_not_current_after_inputs_change(api, docker_mode):
    rid = wait(api, create(api)["id"])["id"]
    assert api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid)).status_code == 201
    api.patch(f"/api/runs/{rid}", json={"test_cases": CASES + [NEW_CASE]})
    j = api.get(f"/api/runs/{rid}/export").json()
    assert j["latest_human_decision"] is None
    assert j["reviews"][-1]["target"] == "system:inputs-changed"
    wait(api, rid)  # verified again, but nobody has approved the new suite
    assert api.get(f"/api/runs/{rid}/export").json()["latest_human_decision"] is None


def test_reviews_cannot_use_the_system_target(client):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X"}).json()["id"]
    r = client.post(f"/api/runs/{rid}/reviews", json={"reviewer": "r", "decision": "reject",
                                                       "target": "system:inputs-changed"})
    assert r.status_code == 422


# ---------- 4. no external input edits while running ----------

@pytest.mark.parametrize("field,value", [("python_source", "x = 2\n"), ("test_cases", [{"id": "z"}])])
def test_external_input_edit_refused_while_running(client, field, value):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X"}).json()["id"]
    client.patch(f"/api/runs/{rid}", json={"status": "running"})
    r = client.patch(f"/api/runs/{rid}", json={field: value})
    assert r.status_code == 409 and "running" in r.json()["detail"]
    assert client.get(f"/api/runs/{rid}").json()[field] is None


# ---------- 5. 4xx, never 500 ----------

def test_null_status_is_a_client_error(client):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X"}).json()["id"]
    assert client.patch(f"/api/runs/{rid}", json={"status": None}).status_code == 422


@pytest.mark.parametrize("method,path,body", [
    ("get", "", None), ("patch", "", {"status": "failed"}), ("get", "/progress", None),
    ("get", "/evidence", None), ("get", "/export", None), ("get", "/reviews", None),
    ("post", "/reviews", {"reviewer": "r", "decision": "reject"}),
    ("post", "/candidate", {"python_source": "x", "editor": "r"})])
@pytest.mark.parametrize("rid", [HUGE, -1, 0])
def test_out_of_range_run_ids_are_client_errors(client, method, path, body, rid):
    kw = {"json": body} if body is not None else {}
    assert 400 <= getattr(client, method)(f"/api/runs/{rid}{path}", **kw).status_code < 500


# ---------- 6. input validation ----------

@pytest.mark.parametrize("body", [
    {"name": "", "cobol_source": "X"}, {"name": "   ", "cobol_source": "X"},
    {"name": "n", "cobol_source": ""}, {"name": "n", "cobol_source": " \n "},
    {"name": "n", "cobol_source": "X", "test_cases": [{"id": "a"}, {"id": "a"}]},
    {"name": "n", "cobol_source": "X" * 500_001},
    {"name": "n", "cobol_source": "X", "python_source": "y" * 500_001},
    {"name": "n" * 201, "cobol_source": "X"}])
def test_bad_new_runs_are_rejected(client, body):
    assert client.post("/api/runs", json=body).status_code == 422


@pytest.mark.parametrize("body", [{"test_cases": [{"id": "a"}, {"id": "a"}]}, {"python_source": "y" * 500_001}])
def test_bad_patches_are_rejected(client, body):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X"}).json()["id"]
    assert client.patch(f"/api/runs/{rid}", json=body).status_code == 422


def test_existing_rows_that_break_the_new_rules_can_still_be_read(client):
    with sqlite3.connect(settings.db_path) as c:
        c.execute("INSERT INTO runs (name, cobol_source, test_cases, created_at) VALUES ('', '', ?, ?)",
                  ('[{"id": "a"}, {"id": "a"}]', db.now()))
    runs = client.get("/api/runs")
    assert runs.status_code == 200 and runs.json()[0]["name"] == ""
    rid = runs.json()[0]["id"]
    assert client.get(f"/api/runs/{rid}").status_code == 200
    assert client.get(f"/api/runs/{rid}/export").status_code == 200
