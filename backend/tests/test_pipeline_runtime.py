"""The wired pipeline end to end: API -> hooks -> worker -> Luzain's pipeline -> sandbox -> SQLite.
MOCKED Docker (replies through ran()) and a fake Gemini client; nothing real is executed."""
import json
import logging
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import pipeline_hooks, pipeline_runtime
from app.config import settings
from app.executor import sandbox
from app.main import app
from app.pipeline.contracts import Budget
from app.pipeline.intelligence import GoogleGeminiGateway
from app.pipeline.review import build_review_report
from app.pipeline_runtime.store import SqliteRunStore
from app.pipeline_runtime.worker import PipelineWorker
from app.schemas import ExecuteRequest, RunResultsUpdate, TestCase
from tests.fakedocker import mounts, ran
from tests.pipeline.test_core_integration import SyntheticLoanRuntime, candidate_source, quoted

COBOL = "* Synthetic reference\n"
RULE = {"id": "R-PENALTY", "description": "Synthetic overdue fee", "cobol_lines": [1], "python_lines": [4],
        "condition": "days > 30", "expected_behavior": "500 fee", "variables": ["days"]}
CASES = [{"id": f"I{d}", "stdin": f"L001|100.00|5.00|{d}\nEND\n", "origin": "initial"} for d in (10, 60)]
store = SqliteRunStore()


class FakeGeminiClient:
    def __init__(self):
        self.requests, self.closed = 0, False
        self.models = SimpleNamespace(generate_content=self._generate)

    def _generate(self, **kw):
        self.requests += 1
        return SimpleNamespace(usage_metadata=None, text=json.dumps(
            {"explanation": "Synthetic, not real Gemini output.", "candidate": candidate_source(30), "rules": [quoted(RULE, candidate_source(30))]}))


def fake_docker(cmd, **kw):
    """Answers with the synthetic loan transcript for the mounted source and stdin."""
    if cmd[1] != "run":
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    source = next(mounts(cmd)["/src"][0].iterdir())
    request = ExecuteRequest(language="python" if source.suffix == ".py" else "cobol",
                             source=source.read_text(encoding="utf-8"),
                             test_cases=[TestCase(id="x", stdin=kw["input"].decode())])
    return ran(cmd, out=SyntheticLoanRuntime(30)(request, budget=Budget()).results[0].stdout.encode())


@pytest.fixture
def gemini(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", fake_docker)
    fake = FakeGeminiClient()
    monkeypatch.setattr(pipeline_runtime, "GoogleGeminiGateway",
                        lambda: GoogleGeminiGateway(model="fake-model", client=fake))
    return fake


@pytest.fixture
def api(gemini):
    with TestClient(app) as c:
        yield c


def create(api, **kw):
    r = api.post("/api/runs", json={"name": "t", "cobol_source": COBOL, "test_cases": CASES} | kw)
    assert r.status_code == 201
    return r.json()


def wait(api, rid, *, until=("completed", "failed"), seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = api.get(f"/api/runs/{rid}").json()
        if run["status"] in until:
            return run
        time.sleep(0.02)
    raise AssertionError(f"run {rid} stayed {run['status']}: {run['progress']}")


# ---------- creation trigger and reverification ----------

def test_new_run_is_translated_verified_and_published(api, gemini):
    created = create(api)
    assert created["status"] == "pending" and created["progress"]["stage"] == "queued"
    run = wait(api, created["id"])
    assert run["status"] == "completed" and run["progress"]["stage"] == "awaiting_review"
    assert run["python_source"] == candidate_source(30) and gemini.requests == 1
    ev = run["evidence"]
    assert ev["execution_mode"] == "mock" and ev["verification"]["mismatched"] == ev["verification"]["errored"] == 0
    assert ev["mutation"]["killed"] > 0
    review = build_review_report(store.get(run["id"]))
    assert review["ready_for_human_review"] and not review["real_execution"]
    assert api.get(f"/api/runs/{run['id']}/evidence").json()["stale"] is False


def test_imported_candidate_is_verified_not_translated(api, gemini):
    run = wait(api, create(api, python_source=candidate_source(31), business_rules=[RULE])["id"])
    assert run["python_source"] == candidate_source(31) and run["evidence"]["verification"]["total"] == 2


def test_edit_reverifies_the_exact_human_source(api, gemini):
    rid = wait(api, create(api)["id"])["id"]
    edited = candidate_source(30) + "# reviewed\n"
    r = api.post(f"/api/runs/{rid}/candidate", json={"python_source": edited, "editor": "r"}).json()
    assert r["reverification"] == "queued" and r["run"]["evidence"] is None
    run = wait(api, rid)
    assert run["status"] == "completed" and run["python_source"] == edited and run["evidence"]


@pytest.mark.parametrize("cases", [None, []])
def test_run_without_test_cases_is_not_started_and_fails_clearly_when_edited(api, gemini, monkeypatch, cases):
    run = create(api, test_cases=cases)
    assert run["status"] == "pending" and run["progress"] is None
    api.post(f"/api/runs/{run['id']}/candidate", json={"python_source": "x = 1\n", "editor": "r"})
    run = wait(api, run["id"])
    assert run["status"] == "failed" and "no test cases" in run["progress"]["message"]


def test_empty_candidate_fails_clearly(api, gemini):
    run = wait(api, create(api, python_source="  ")["id"])
    assert run["status"] == "failed" and "empty" in run["progress"]["message"] and not gemini.requests


def bypass(rid, column, value):
    """A write straight to SQLite, as if it had got past the API's running check."""
    from app import db
    with db.connect() as c:
        c.execute(f"UPDATE runs SET {column} = ? WHERE id = ?", (value, rid))


@pytest.mark.parametrize("moment", ["translating", "executing"])
def test_python_replaced_during_a_run_is_verified_instead_of_the_old_code(api, gemini, monkeypatch, moment):
    mine = candidate_source(30) + "# patched during the run\n"
    ids, patched = [], []

    once = threading.Lock()  # cases run side by side: only one of them may patch

    def patch_once():
        with once:
            if not patched:
                patched.append(api.patch(f"/api/runs/{ids[0]}", json={"python_source": mine}).status_code)
                bypass(ids[0], "python_source", mine)  # the safety net is for writes that get past the API

    if moment == "translating":
        generate = gemini.models.generate_content
        gemini.models.generate_content = lambda **kw: (ready.wait(10), patch_once(), generate(**kw))[-1]
    else:
        def docker(cmd, **kw):
            if cmd[1] == "run":
                ready.wait(10)
                patch_once()
            return fake_docker(cmd, **kw)
        monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", docker)
    ready = threading.Event()
    ids.append(create(api)["id"])
    ready.set()
    run = wait(api, ids[0])
    assert patched == [409]
    assert run["status"] == "completed" and run["python_source"] == mine and gemini.requests == 1
    assert api.get(f"/api/runs/{ids[0]}/evidence").json()["stale"] is False


def test_missing_docker_fails_the_run_with_honest_evidence(api, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
    monkeypatch.setattr(settings, "docker_bin", "verishift-no-such-docker-binary")
    run = wait(api, create(api)["id"])
    assert run["status"] == "failed" and run["evidence"]["verification"]["errored"] == 2
    assert run["mutation"] is None


def test_test_cases_replaced_during_a_run_are_verified_not_overwritten(api, gemini, monkeypatch):
    """The core refuses to publish over a changed suite; the worker must verify the new one."""
    ids, patched = [], []
    extra = {"id": "I-extra", "stdin": "L009|500.00|1.00|31\nEND\n", "origin": "manual"}

    once = threading.Lock()  # cases run side by side: only one of them may patch

    def docker(cmd, **kw):
        with once:
            if cmd[1] == "run" and not patched:
                ready.wait(10)
                patched.append(api.patch(f"/api/runs/{ids[0]}", json={"test_cases": CASES + [extra]}).status_code)
                bypass(ids[0], "test_cases", json.dumps(CASES + [extra]))
        return fake_docker(cmd, **kw)
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", docker)
    ready = threading.Event()
    ids.append(create(api, python_source=candidate_source(30), business_rules=[RULE])["id"])
    ready.set()
    run = wait(api, ids[0])
    assert patched == [409] and run["status"] == "completed"
    stored = {c["id"]: c for c in run["test_cases"]}
    assert stored["I-extra"]["stdin"] == extra["stdin"]  # the person's edit survived
    assert "I-extra" in {c["test_case_id"] for c in run["evidence"]["verification"]["cases"]}
    assert api.get(f"/api/runs/{ids[0]}/evidence").json()["stale"] is False


def test_reverification_stores_rules_bound_to_the_verified_candidate(api, gemini):
    from app.pipeline.contracts import source_sha256
    run = wait(api, create(api, python_source=candidate_source(31), business_rules=[RULE])["id"])
    assert run["status"] == "completed"
    [rule] = run["business_rules"]
    assert rule["id"] == RULE["id"] and rule["candidate_sha256"] == source_sha256(candidate_source(31))
    assert rule["cobol_lines"] == RULE["cobol_lines"] and gemini.requests == 0


# ---------- without configuration ----------

def test_without_gemini_configuration_the_api_still_works(client):
    run = client.post("/api/runs", json={"name": "t", "cobol_source": COBOL, "test_cases": CASES}).json()
    assert run["status"] == "pending" and run["progress"] is None
    r = client.post(f"/api/runs/{run['id']}/candidate", json={"python_source": "x", "editor": "r"}).json()
    assert r["reverification"] == "no_pipeline_registered"


def test_configuration_failure_is_logged_without_details(client, monkeypatch, caplog):
    monkeypatch.setenv("GEMINI_API_KEY", "SECRET-VALUE")  # GEMINI_MODEL is missing
    with caplog.at_level(logging.WARNING):
        assert pipeline_runtime.start_pipeline() is None
    assert "pipeline disabled (configuration error)" in caplog.text and "SECRET-VALUE" not in caplog.text


def test_shutdown_unregisters_hooks_and_closes_the_worker(gemini):
    before = (list(pipeline_hooks._handlers), list(pipeline_hooks._initial_handlers))
    with TestClient(app):
        assert len(pipeline_hooks._handlers) == len(before[0]) + 1
    assert (pipeline_hooks._handlers, pipeline_hooks._initial_handlers) == before
    assert not [t for t in threading.enumerate() if t.name == "verishift-pipeline"]


def test_hooks_are_registered_once(gemini):
    with TestClient(app):
        fn = pipeline_hooks._handlers[-1]
        pipeline_hooks.register_reverify(fn)
        assert pipeline_hooks._handlers.count(fn) == 1


# ---------- worker ----------

class Service:
    """Stands in for PipelineService: records jobs, then acts on the run like a pipeline would."""
    gemini = object()  # a model is configured, as for the initial and re-verification jobs these tests submit
    def __init__(self, store, action=None):
        self.store, self.calls, self.action = store, [], action or self.complete

    def complete(self, rid):
        self.store.update(rid, RunResultsUpdate(status="running"))
        self.store.update(rid, RunResultsUpdate(status="completed"))

    def on_initial_run(self, rid):
        self.calls.append(("initial", rid))
        self.action(rid)

    def on_candidate_edit(self, rid):
        self.calls.append(("reverify", rid))
        self.action(rid)


@pytest.fixture
def worker_for():
    workers = []

    def make(action=None):
        job_store = SqliteRunStore()
        service = Service(job_store, action)
        w = PipelineWorker(service, job_store)
        workers.append(w)
        w.start()
        return w, service
    yield make
    for w in workers:
        w.stop()
        assert not w._thread.is_alive()


def new_run(client, **kw):
    return client.post("/api/runs", json={"name": "t", "cobol_source": COBOL, "test_cases": CASES} | kw).json()["id"]


def test_second_job_waits_and_uses_the_latest_code(client, worker_for):
    a, b, c = (new_run(client) for _ in range(3))
    started, release, active, peak = threading.Event(), threading.Event(), [0], [0]

    def action(rid):
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        started.set()
        assert release.wait(10)
        service.complete(rid)
        active[0] -= 1
    w, service = worker_for(action)
    w.submit(a)
    assert started.wait(10)
    w.submit(b); w.submit(c)
    client.patch(f"/api/runs/{b}", json={"python_source": "x = 1\n"})  # edited while waiting
    w.submit(b)
    release.set()
    for rid in (a, b, c):
        assert wait(client, rid)["status"] == "completed"
    assert service.calls == [("initial", a), ("reverify", b), ("initial", c)] and peak[0] == 1


@pytest.mark.parametrize("claimed", [False, True])
def test_stopped_job_does_not_leave_the_run_unfinished(client, worker_for, claimed):
    def action(rid):
        if claimed:
            service.store.update(rid, RunResultsUpdate(status="running", progress={"stage": "comparing"}))
        raise RuntimeError("SECRET provider text")
    w, service = worker_for(action)
    rid = new_run(client)
    w.submit(rid)
    run = wait(client, rid)
    assert run["status"] == "failed" and run["progress"]["stage"] == ("comparing" if claimed else "starting")
    assert "RuntimeError" in run["progress"]["message"] and "SECRET" not in run["progress"]["message"]


def test_job_that_returns_without_finishing_is_failed(client, worker_for):
    w, service = worker_for(lambda rid: service.store.update(rid, RunResultsUpdate(status="running")))
    rid = new_run(client)
    w.submit(rid)
    assert wait(client, rid)["status"] == "failed"


def test_worker_skips_missing_and_foreign_runs_and_continues(client, worker_for):
    w, service = worker_for()
    foreign, good = new_run(client), new_run(client)
    store.update(foreign, RunResultsUpdate(status="running"))  # an external pipeline owns it
    for rid in (999, foreign, good):
        w.submit(rid)
    assert wait(client, good)["status"] == "completed"
    assert service.calls == [("initial", good)] and store.get(foreign).status == "running"


# ---------- startup recovery ----------

def leftovers(c):
    """Runs as a previous process could have left them."""
    ids = {s: new_run(c) for s in ("untouched", "running", "queued", "edited")}
    store.update(ids["running"], RunResultsUpdate(status="running", progress={"stage": "mutation_testing"}))
    store.update(ids["queued"], RunResultsUpdate(progress={"stage": "queued"}))
    assert c.patch(f"/api/runs/{ids['edited']}", json={"python_source": candidate_source(30)}).json()[
        "progress"]["stage"] == "queued"
    return ids


def test_restart_fails_interrupted_runs_and_resumes_queued_ones(client, gemini):
    ids = leftovers(client)
    with TestClient(app) as c:
        assert wait(c, ids["queued"])["status"] == wait(c, ids["edited"])["status"] == "completed"
        assert gemini.requests == 1  # only the run without a candidate is translated
        run = c.get(f"/api/runs/{ids['running']}").json()
        assert run["status"] == "failed" and run["progress"]["stage"] == "mutation_testing"
        assert "restart" in run["progress"]["message"]
        assert c.get(f"/api/runs/{ids['untouched']}").json()["status"] == "pending"


def test_restart_without_configuration_fails_queued_runs_clearly(client):
    ids = leftovers(client)
    assert pipeline_runtime.start_pipeline() is None
    for s in ("queued", "edited"):
        run = store.get(ids[s])
        assert run.status == "failed" and "not configured" in run.progress.message
    assert store.get(ids["untouched"]).status == "pending"


def test_jobs_waiting_at_shutdown_stay_queued(client, worker_for):
    started, release = threading.Event(), threading.Event()

    def action(rid):
        started.set()
        release.wait(10)
        service.complete(rid)
    w, service = worker_for(action)
    first, second = new_run(client), new_run(client)
    store.update(second, RunResultsUpdate(progress={"stage": "queued"}))
    w.submit(first); w.submit(second)
    assert started.wait(10)
    stopper = threading.Thread(target=w.stop)
    stopper.start()
    while not w._stopping:
        time.sleep(0.01)
    release.set()
    stopper.join()
    assert store.get(first).status == "completed" and len(service.calls) == 1
    assert store.get(second).progress.stage == "queued"
