"""The modernization route. Every model answer here is SCRIPTED (hand-written Python returned by a fake
client), never Gemini output, and the local executor is a labelled mock of the sandbox."""
import json
import re
import threading
from types import SimpleNamespace

import pytest

from app.executor import sandbox
from app.pipeline.intelligence import GoogleGeminiGateway
from app.workflows import modernize
from tests import workflow_fixture as fx
from tests.test_workflows import finished, import_project


class Scripted:
    def __init__(self, modules=None, error=None, text=None, hold=None):
        self.modules, self.error, self.text, self.hold = modules or fx.python_modules(), error, text, hold
        self.calls = 0
        self.models = SimpleNamespace(generate_content=self._generate)

    def _generate(self, **kw):
        self.calls += 1
        if self.hold:
            assert self.hold.wait(10)
        if self.error:
            raise self.error
        program = re.search(r"PROGRAM-ID\. (\w+)\.", kw["contents"]).group(1)
        return SimpleNamespace(usage_metadata=None, text=self.text or json.dumps({
            "explanation": "scripted test response", "candidate": self.modules[program], "rules": [],
            "uncertainties": [], "unsupported_constructs": []}))


class ProviderError(Exception):
    def __init__(self, code):
        super().__init__("provider text that must never be stored: secret-123")
        self.code = code


@pytest.fixture(autouse=True)
def local_sandbox(monkeypatch):
    monkeypatch.setattr(sandbox, "run_case", fx.local_python)
    modernize._cache.clear()


def script(monkeypatch, **kw):
    model = Scripted(**kw)
    monkeypatch.setattr(modernize, "gateway_factory",
                        lambda: GoogleGeminiGateway(model="fake-model", client=model, attempts=1, cache_size=0))
    return model


def start(client, project, **body):
    return client.post(f"/api/projects/{project}/workflow-modernizations", json=body)


def test_a_generated_candidate_is_stored_discoverable_and_previewed_exactly(client, monkeypatch):
    model = script(monkeypatch)
    project = import_project(client)
    queued = start(client, project)
    assert queued.status_code == 202, queued.text
    assert queued.json()["candidate_run_id"] == queued.json()["id"] and not queued.json()["duplicate"]
    run = finished(client, queued)
    assert (run["status"], run["stage"], run["origin"]) == ("completed", "finished", "generated"), run["problems"]
    assert run["has_candidate"] and set(run["modules"]) == {"FILTER", "TOTAL"}
    assert run["datasets"]["DEMO.OUT"]["content"] == "00030\n"
    listed = client.get(f"/api/projects/{project}/workflow-runs").json()[0]
    assert (listed["id"], listed["has_candidate"], listed["origin"]) == (run["id"], True, "generated")
    preview = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "candidate_run_id": run["id"],
        "datasets": {"DEMO.IN": "007\n"}}))
    assert preview["candidate_sha256"] == run["candidate_sha256"] and preview["candidate"] == run["candidate"]
    assert (preview["origin"], preview["parent_run_id"]) == ("generated", run["id"])
    assert preview["datasets"]["DEMO.OUT"]["content"] == "00007\n" and model.calls == 2  # preview calls no model
    repair = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": fx.python_modules(), "parent_run_id": run["id"]}))
    assert (repair["origin"], repair["parent_run_id"]) == ("submitted", run["id"])
    assert client.get(f"/api/workflow-runs/{run['id']}").json() == run  # the original is untouched


@pytest.mark.parametrize("kw, status, code", [
    ({"error": ProviderError(429)}, "incomplete", "gemini_quota"),
    ({"error": ProviderError(401)}, "incomplete", "gemini_auth"),
    ({"error": ProviderError(503)}, "incomplete", "gemini_transient"),
    ({"error": TimeoutError("secret-123")}, "incomplete", "gemini_transient"),
    ({"text": "not json"}, "failed", "invalid_response"),
    ({"modules": {"FILTER": "def (", "TOTAL": "def ("}}, "failed", "candidate_syntax"),
    ({"modules": {"FILTER": "pass\n", "TOTAL": "pass\n"}}, "failed", "candidate_datasets"),
])
def test_a_failed_generation_is_reported_and_never_becomes_a_candidate(client, monkeypatch, kw, status, code):
    script(monkeypatch, **kw)
    project = import_project(client)
    run = finished(client, start(client, project))
    assert (run["status"], run["error_code"]) == (status, code), run["problems"]
    assert not run["has_candidate"] and run["candidate_sha256"] is None and run["execution"] is None
    assert "secret-123" not in json.dumps(run)
    reuse = client.post("/api/workflow-runs", json={"project_id": project, "side": "python",
                                                    "candidate_run_id": run["id"]})
    assert reuse.json()["detail"]["code"] == "candidate_not_found", reuse.text


def test_an_identical_request_in_flight_is_not_generated_twice(client, monkeypatch):
    release = threading.Event()
    model = script(monkeypatch, hold=release)
    project = import_project(client)
    first = start(client, project)
    second = start(client, project)
    pending = client.post("/api/workflow-runs", json={"project_id": project, "side": "python",
                                                      "candidate_run_id": first.json()["id"]})
    release.set()
    assert second.json()["id"] == first.json()["id"] and second.json()["duplicate"]
    assert pending.json()["detail"]["code"] == "candidate_not_ready", pending.text
    assert finished(client, first)["status"] == "completed" and model.calls == 2


def test_modernization_refuses_what_it_cannot_do(client, monkeypatch):
    project = import_project(client)
    response = start(client, project)  # conftest removes the Gemini settings
    assert response.status_code == 503 and response.json()["detail"]["code"] == "gemini_unavailable"
    model = script(monkeypatch)
    assert start(client, 999).status_code == 404
    assert start(client, project, datasets={"DEMO.EXTRA": "1"}).json()["detail"]["code"] == "invalid_inputs"
    assert client.get(f"/api/projects/{project}/workflow-runs").json() == [] and model.calls == 0


def test_older_request_names_still_work_and_conflicts_are_refused(client):
    project = import_project(client)
    body = {"project_id": project, "lane": "modernized", "inputs": {"DEMO.IN": "004\n"},
            "candidate": {"plan": {"jobs": []}, "modules": fx.python_modules()}}
    response = client.post("/api/workflow-runs", json=body)
    assert response.json()["ignored"] == ["candidate.plan"], response.text
    run = finished(client, response)
    assert (run["side"], run["lane"], run["origin"]) == ("python", "modernized", "submitted")
    assert [(s["job"], s["state"], s["status"]) for s in run["steps"]][0][1:] == ("succeeded", "completed")
    for conflict in ({"side": "cobol"}, {"datasets": {"DEMO.IN": "005\n"}}):
        refused = client.post("/api/workflow-runs", json={**body, **conflict})
        assert refused.json()["detail"]["code"] == "conflicting_fields", refused.text


@pytest.mark.parametrize("numbers, state, reason", [
    ("001\nxx\n", "succeeded", None),                  # FILTER returns 4: still allowed
    ("", "skipped_condition", "job_condition"),        # FILTER returns 8: TOTAL's job is not wanted
])
def test_a_skipped_step_says_why_and_is_not_a_failure(client, numbers, state, reason):
    project = import_project(client)
    run = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": fx.python_modules(),
        "datasets": {"DEMO.IN": numbers}}))
    total = run["steps"][1]
    assert (total["state"], total["reason"]) == (state, reason), run["steps"]
    assert run["status"] == "completed"


def test_a_missing_output_is_a_failure_and_not_a_condition_skip(client):
    project = import_project(client)
    modules = fx.python_modules() | {"FILTER": "open('NUMIN').read()\nopen('NUMOUT')  if False else None\n"}
    run = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": modules}))
    first, second = run["steps"]
    assert (first["status"], first["state"]) == ("completed", "missing_output")
    assert (second["status"], second["reason"]) == ("not_executed", "missing_input")
    assert run["status"] == "failed"


def test_a_candidate_survives_a_restart_and_is_not_generated_again(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app
    monkeypatch.setattr(settings, "db_path", tmp_path / "restart.db")
    model = script(monkeypatch)
    with TestClient(app) as client:
        project = import_project(client)
        first = finished(client, start(client, project))
    modernize._cache.clear()
    with TestClient(app) as client:
        assert client.get(f"/api/workflow-runs/{first['id']}").json() == first
        preview = finished(client, client.post("/api/workflow-runs", json={
            "project_id": project, "side": "python", "candidate_run_id": first["id"]}))
    assert preview["candidate"] == first["candidate"] and model.calls == 2
