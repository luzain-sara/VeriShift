"""Access control, body limits, repair cancellation and concurrent writers."""
from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from app import repair
from app.config import settings
from app.main import app
from app.pipeline.intelligence import GoogleGeminiGateway
from tests.pipeline.test_core_integration import candidate_source
from tests.test_pipeline_runtime import api, create, gemini, wait  # noqa: F401  (fixtures)

LOCAL = ("127.0.0.1", 50000)


@pytest.fixture
def local(api):
    """A client the guard sees as a real network peer on this machine."""
    return TestClient(app, client=LOCAL, base_url="http://localhost:8000")


def code(response) -> str:
    return response.json()["detail"]["code"]


def test_without_a_token_only_this_machine_is_answered(api, local):
    assert local.get("/api/health").status_code == 200
    for peer in ("192.168.1.20", "10.0.0.5", "8.8.8.8", "::ffff:8.8.8.8"):
        remote = TestClient(app, client=(peer, 1), base_url="http://localhost")
        assert code(remote.get("/api/runs")) == "forbidden_client"
    assert TestClient(app, client=("::1", 1), base_url="http://[::1]:8000").get("/api/runs").status_code == 200
    rebound = TestClient(app, client=LOCAL, base_url="http://attacker.example:8000")
    assert code(rebound.get("/api/runs")) == "forbidden_host"


def test_other_web_pages_cannot_post(api, local):
    project = {"name": "x"}
    for origin in ("https://attacker.example", "null", "http://localhost.attacker.example"):
        r = local.post("/api/projects", content=json.dumps(project), headers={"Origin": origin})
        assert (r.status_code, code(r)) == (403, "forbidden_origin")
    for origin in ("http://localhost:5173", "http://127.0.0.1:5174", "http://localhost:8000"):
        assert local.post("/api/projects", json=project, headers={"Origin": origin}).status_code == 201
    assert local.get("/api/projects", headers={"Origin": "https://attacker.example"}).status_code == 200


def test_token_mode(api, monkeypatch):
    monkeypatch.setattr(settings, "api_token", "test-token-value")
    remote = TestClient(app, client=("10.0.0.5", 1), base_url="http://build-server")
    assert remote.get("/api/health").status_code == 200
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "test-token-value"}):
        r = remote.get("/api/runs", headers=headers)
        assert (r.status_code, code(r)) == (401, "unauthorized") and "test-token-value" not in r.text
    assert remote.get("/api/runs", headers={"Authorization": "Bearer test-token-value"}).status_code == 200


def test_large_bodies_are_refused_before_parsing(api, monkeypatch):
    monkeypatch.setattr(settings, "max_body_bytes", 1000)
    big = json.dumps({"name": "x" * 2000})
    headers = {"Content-Type": "application/json"}
    assert code(api.post("/api/projects", content=big, headers=headers)) == "request_too_large"
    chunked = api.post("/api/projects", content=iter([big[:600].encode(), big[600:].encode()]), headers=headers)
    assert (chunked.status_code, code(chunked)) == (413, "request_too_large")
    assert api.post("/api/projects", content=iter([b'{"name":', b'"ok"}']), headers=headers).status_code == 201
    assert api.get("/api/projects").json()[0]["name"] == "ok"


def together(calls):
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return [f.result() for f in [pool.submit(call) for call in calls]]


def failing_run(api) -> tuple[int, str]:
    rid = wait(api, create(api, python_source=candidate_source(90))["id"])["id"]
    return rid, api.get(f"/api/runs/{rid}/evidence").json()["candidate_sha256"]


def test_concurrent_edits_of_one_version_apply_once(api):
    rid, sha = failing_run(api)
    edits = [candidate_source(30) + f"# {i}\n" for i in range(6)]
    results = together([lambda s=s: api.post(f"/api/runs/{rid}/candidate", json={
        "python_source": s, "editor": "r", "expected_candidate_sha256": sha}) for s in edits])
    assert sorted(r.status_code for r in results) == [200] + [409] * 5
    wait(api, rid)
    versions = api.get(f"/api/runs/{rid}/versions").json()["versions"]
    assert [v["version"] for v in versions] == [1, 2] and versions[1]["python_source"] in edits


def test_concurrent_identical_imports_make_one_snapshot(api):
    project = api.post("/api/projects", json={"name": "p"}).json()["id"]
    files = {"files": [{"path": "A.cbl", "content": "PROCEDURE DIVISION.\n    STOP RUN.\n"}]}
    results = together([lambda: api.post(f"/api/projects/{project}/import", json=files) for _ in range(6)])
    assert sorted(r.status_code for r in results) == [200] * 5 + [201]
    assert len(api.get(f"/api/projects/{project}").json()["snapshots"]) == 1


def fake_repairer(monkeypatch, during=lambda: None, fail=False):
    def generate_content(**kwargs):
        during()
        if fail:
            raise TimeoutError("secret detail")
        return SimpleNamespace(usage_metadata=None, text=json.dumps(
            {"candidate": candidate_source(30), "reason": "threshold"}))
    fake = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    monkeypatch.setattr(repair, "gateway_factory", lambda: GoogleGeminiGateway(model="fake-model", client=fake))


def test_background_repair(api, monkeypatch):
    rid, sha = failing_run(api)
    fake_repairer(monkeypatch)
    r = api.post(f"/api/runs/{rid}/repair-proposals", json={"expected_candidate_sha256": sha, "background": True})
    assert r.status_code == 202 and r.json()["status"] == "generating"
    assert api.get(f"/api/runs/{rid}/repair-proposals").json()[0]["status"] == "proposed"
    fake_repairer(monkeypatch, fail=True)
    r = api.post(f"/api/runs/{rid}/repair-proposals", json={"expected_candidate_sha256": sha, "background": True})
    assert r.status_code == 202
    listed = api.get(f"/api/runs/{rid}/repair-proposals").json()
    assert listed[1]["status"] == "failed" and "secret detail" not in json.dumps(listed)


def test_a_repair_answered_by_the_fallback_records_that_model(api, monkeypatch):
    rid, sha = failing_run(api)

    class Overloaded(Exception):
        code, status = 503, "UNAVAILABLE"

    def generate_content(**kwargs):
        if kwargs["model"] == "fake-model":
            raise Overloaded()
        return SimpleNamespace(usage_metadata=None, text=json.dumps(
            {"candidate": candidate_source(30), "reason": "threshold"}))

    fake = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    monkeypatch.setattr(repair, "gateway_factory",
                        lambda: GoogleGeminiGateway(model="fake-model", client=fake))
    api.post(f"/api/runs/{rid}/repair-proposals", json={"expected_candidate_sha256": sha})
    row = api.get(f"/api/runs/{rid}/repair-proposals").json()[0]
    assert row["status"] == "proposed" and row["model"] == "gemini-3.1-flash-lite"


@pytest.mark.parametrize("fail", [False, True])
def test_cancelling_while_gemini_answers_discards_the_answer(api, monkeypatch, fail):
    rid, sha = failing_run(api)
    cancelled = []

    def cancel():
        pid = api.get(f"/api/runs/{rid}/repair-proposals").json()[0]["id"]
        cancelled.append(api.post(f"/api/runs/{rid}/repair-proposals/{pid}/cancel", json={"editor": "r"}))

    fake_repairer(monkeypatch, during=cancel, fail=fail)
    r = api.post(f"/api/runs/{rid}/repair-proposals", json={"expected_candidate_sha256": sha})
    assert cancelled[0].json()["status"] == "cancelled"
    assert r.status_code == (502 if fail else 409)
    row = api.get(f"/api/runs/{rid}/repair-proposals").json()[0]
    assert row["status"] == "cancelled" and row["proposed_source"] is None and row["decided_by"] == "r"
    again = api.post(f"/api/runs/{rid}/repair-proposals/{row['id']}/cancel", json={"editor": "r"})
    assert code(again) == "proposal_not_open"
