"""Usage records, cancellation, checkpoint suite restore, rate limiting and run paging.
Gemini and execution are test doubles."""
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from app import cancellation, db, usage_store
from app.pipeline import usage
from app.pipeline.contracts import Budget
from app.pipeline.intelligence import GoogleGeminiGateway, TestProposals
from app.pipeline_runtime.store import SqliteRunStore
from app.projects.dependencies import explain
from tests.test_pipeline_runtime import api, create, gemini, wait  # noqa: F401  (fixtures)
from tests.test_v2_governance import Repairer, mismatched, propose  # noqa: F401  (fixtures)


def client(metadata, version=None):
    response = SimpleNamespace(text='{"records": []}', usage_metadata=metadata, model_version=version)
    return SimpleNamespace(models=SimpleNamespace(generate_content=lambda **_: response))


def call(metadata, version=None):
    with usage.collect() as calls:
        GoogleGeminiGateway(model="m", client=client(metadata, version)).generate(
            "p", TestProposals, budget=Budget(), max_tokens=8000)
    return calls[0]


def test_usage_records_only_what_the_provider_reported(monkeypatch):
    silent = call(None)
    assert silent["operation"] == "test_generation" and silent["outcome"] == "ok"
    assert silent["model"] is None and silent["total_tokens"] is None and silent["estimated_cost_usd"] is None
    counts = SimpleNamespace(prompt_token_count=1000, candidates_token_count=500, total_token_count=1500)
    assert call(counts, "m-001")["estimated_cost_usd"] is None  # no prices configured
    monkeypatch.setenv("VERISHIFT_GEMINI_INPUT_USD_PER_MTOK", "1")
    monkeypatch.setenv("VERISHIFT_GEMINI_OUTPUT_USD_PER_MTOK", "2")
    priced = call(counts, "m-001")
    assert (priced["model"], priced["total_tokens"], priced["estimated_cost_usd"]) == ("m-001", 1500, 0.002)


def test_usage_is_stored_listed_and_exported(api):
    rid = create(api)["id"]
    wait(api, rid)
    counts = SimpleNamespace(prompt_token_count=1, candidates_token_count=2, total_token_count=3)
    usage_store.save(rid, "x = 1\n", [call(counts)])
    rows = api.get(f"/api/runs/{rid}/ai-usage").json()["calls"]
    assert "translation" in {r["operation"] for r in rows}  # recorded by the pipeline itself
    assert rows[-1]["total_tokens"] == 3 and len(rows[-1]["candidate_sha256"]) == 64
    assert api.get(f"/api/runs/{rid}/export").json()["ai_usage"] == rows


@pytest.mark.parametrize("broken", [False, True])
def test_usage_is_committed_with_the_finishing_write(api, monkeypatch, broken):
    """Reads the table on the worker thread the moment the terminal state is committed."""
    seen, settled = [], threading.Event()
    update, settle = SqliteRunStore.update, SqliteRunStore.settle

    def observe(self, run_id, body):
        run = update(self, run_id, body)
        if body.status in ("completed", "failed"):
            with db.connect() as c:
                seen.append((run.status.value, [r["operation"] for r in usage_store.listing(c, run_id)]))
        return run

    def settling(self, run_id, reason):
        again = settle(self, run_id, reason)
        settled.set()
        return again

    insert = getattr(usage_store, "insert", None)

    def refuse_once(*args):
        monkeypatch.setattr(usage_store, "insert", insert)
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(SqliteRunStore, "update", observe)
    monkeypatch.setattr(SqliteRunStore, "settle", settling)
    if broken:
        monkeypatch.setattr(usage_store, "insert", refuse_once)
    rid = create(api)["id"]
    assert wait(api, rid)["status"] == "completed"
    assert settled.wait(20)
    assert seen == [("completed", [] if broken else ["translation"])]
    rows = api.get(f"/api/runs/{rid}/ai-usage").json()["calls"]
    assert [r["operation"] for r in rows] == ["translation"]  # stored exactly once, retried if refused


def set_state(rid, status, stage):
    with db.connect() as c:
        c.execute("UPDATE runs SET status = ?, progress = ? WHERE id = ?",
                  (status, '{"stage": "%s", "message": ""}' % stage, rid))


def test_cancel(api):
    rid = create(api)["id"]
    wait(api, rid)
    body = {"editor": "e"}
    assert api.post(f"/api/runs/{rid}/cancel", json=body).status_code == 409
    set_state(rid, "pending", "queued")
    assert api.post(f"/api/runs/{rid}/cancel", json=body).json()["state"] == "cancelled"
    assert api.get(f"/api/runs/{rid}").json()["status"] == "failed"
    set_state(rid, "running", "comparing")
    assert api.post(f"/api/runs/{rid}/cancel", json=body).json()["state"] == "cancel_requested"
    assert cancellation.requested(rid)
    cancellation.clear(rid)


def test_a_cancelled_job_does_not_complete(api, monkeypatch):
    monkeypatch.setattr("app.pipeline_runtime.store.SqliteRunStore.cancel_requested", lambda self, run_id: True)
    run = wait(api, create(api)["id"])
    assert run["status"] == "failed" and run["verification"] is None
    assert "RunCancelled" in run["progress"]["message"]


def test_checkpoint_restores_the_test_suite(api):
    pid = api.post("/api/projects", json={"name": "p"}).json()["id"]
    source = "IDENTIFICATION DIVISION.\nPROGRAM-ID. A.\nPROCEDURE DIVISION.\n    STOP RUN.\n"
    sid = api.post(f"/api/projects/{pid}/import",
                   json={"files": [{"path": "a.cbl", "content": source}]}).json()["snapshot"]["id"]
    cases = [{"id": "A", "stdin": "1\n"}]
    rid = create(api, cobol_source=None, project_id=pid, snapshot_id=sid, module_path="a.cbl",
                 python_source="print(1)\n", test_cases=cases)["id"]
    wait(api, rid)
    checkpoint = api.post(f"/api/projects/{pid}/checkpoints", json={"name": "c", "created_by": "me"}).json()
    assert checkpoint["entries"][0]["suite_restorable"] and "test_cases" not in checkpoint["entries"][0]
    assert api.patch(f"/api/runs/{rid}", json={"test_cases": [{"id": "B", "stdin": "2\n"}]}).status_code == 200
    sha = wait(api, rid) and api.get(f"/api/runs/{rid}/evidence").json()["candidate_sha256"]
    url = f"/api/projects/{pid}/checkpoints/{checkpoint['id']}/restore"
    assert api.post(url, json={"editor": "e"}).json()["suites_restored"] == []  # only when asked
    assert api.post(url, json={"editor": "e", "restore_test_suites": True}).status_code == 409
    done = api.post(url, json={"editor": "e", "restore_test_suites": True,
                               "expected_candidate_sha256s": {str(rid): sha}}).json()
    assert done["suites_restored"] == [rid]
    assert [c["id"] for c in wait(api, rid)["test_cases"]][:1] == ["A"]

    # Candidate and suite both changed: restored together.
    now = api.get(f"/api/runs/{rid}/evidence").json()["candidate_sha256"]
    assert api.post(f"/api/runs/{rid}/candidate", json={
        "python_source": "print(2)\n", "editor": "e", "expected_candidate_sha256": now}).status_code == 200
    wait(api, rid)
    assert api.patch(f"/api/runs/{rid}", json={"test_cases": [{"id": "B", "stdin": "2\n"}]}).status_code == 200
    changed = wait(api, rid) and api.get(f"/api/runs/{rid}/evidence").json()["candidate_sha256"]
    done = api.post(url, json={"editor": "e", "restore_test_suites": True,
                               "expected_candidate_sha256s": {str(rid): changed}}).json()
    assert done["restored"] == [rid] == done["suites_restored"]
    run = wait(api, rid)
    assert run["python_source"] == "print(1)\n" and run["test_cases"][0]["id"] == "A"


def test_repair_records_its_context(api, mismatched, monkeypatch):
    Repairer(monkeypatch)
    proposal = propose(api, mismatched).json()
    assert proposal["context"]["failing_case_ids"]
    assert set(proposal["context"]) == {"failing_case_ids", "differential_failures", "contract_violations", "surviving_mutants",
                                        "remaining_gaps"}


def test_rate_limit_is_opt_in_and_only_for_expensive_posts(api, monkeypatch):
    for _ in range(3):
        assert api.post("/api/projects/1/import-git", json={}).status_code != 429
    monkeypatch.setenv("VERISHIFT_RATE_LIMIT_PER_MINUTE", "2")
    codes = [api.post("/api/runs", json={}).status_code for _ in range(3)]
    assert codes == [422, 422, 429]
    limited = api.post("/api/runs", json={})
    assert limited.json()["detail"]["code"] == "rate_limited" and int(limited.headers["retry-after"]) >= 1
    assert api.get("/api/runs").status_code == 200


def test_run_list_paging(api):
    ids = [create(api, test_cases=None)["id"] for _ in range(3)]
    assert [r["id"] for r in api.get("/api/runs").json()] == ids[::-1]
    page = api.get("/api/runs?limit=1&offset=1")
    assert [r["id"] for r in page.json()] == [ids[1]] and page.headers["x-total-count"] == "3"
    assert api.get("/api/runs?limit=0").status_code == 422


def test_eligibility_explanation():
    blocking = {"path": "a.cbl", "line": 2, "message": "EXEC SQL is not supported", "blocking": True}
    assert explain(False, [blocking]) == "Cannot be modernized: a.cbl:2 EXEC SQL is not supported."
    assert explain(True, []) == "Can be modernized."
