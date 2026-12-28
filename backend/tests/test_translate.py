"""POST /api/runs/{id}/translate: the same run is queued again, once, with its inputs untouched."""
import pytest

from app import db, pipeline_hooks

TESTS = [{"id": "T1", "stdin": "1\n", "origin": "manual"}]


@pytest.fixture
def queue():
    pipeline_hooks.clear()
    jobs = []
    yield jobs
    pipeline_hooks.clear()


def create(client, **extra):
    body = {"name": "r", "cobol_source": "x", "test_cases": TESTS, **extra}
    return client.post("/api/runs", json=body).json()


def translate(client, run_id):
    return client.post(f"/api/runs/{run_id}/translate")


def test_an_unstarted_or_failed_run_is_queued_once_with_the_same_inputs(client, queue):
    run = create(client)  # no translator yet: never queued
    assert run["progress"] is None
    assert translate(client, run["id"]).json()["detail"]["code"] == "translation_unavailable"
    assert client.get("/api/health").json()["translation"]["available"] is False

    pipeline_hooks.register_initial(queue.append)
    assert client.get("/api/health").json()["translation"]["available"] is True
    assert translate(client, run["id"]).status_code == 202
    assert translate(client, run["id"]).json()["detail"]["code"] == "run_not_ready"
    assert queue == [run["id"]]

    client.patch(f"/api/runs/{run['id']}", json={"status": "running"})
    client.patch(f"/api/runs/{run['id']}", json={"status": "failed"})
    assert translate(client, run["id"]).status_code == 202
    after = client.get(f"/api/runs/{run['id']}").json()
    assert after["status"] == "pending" and after["progress"]["stage"] == "queued"
    assert after["test_cases"] == run["test_cases"] and after["cobol_source"] == "x"
    assert queue == [run["id"]] * 2


@pytest.mark.parametrize("extra, code", [({"python_source": "print()"}, "has_candidate"), ({"test_cases": []}, "no_tests")])
def test_a_run_that_has_nothing_to_translate_is_refused(client, queue, extra, code):
    pipeline_hooks.register_initial(queue.append)
    run = create(client, **extra)
    queue.clear()
    client.patch(f"/api/runs/{run['id']}", json={"status": "running"})
    client.patch(f"/api/runs/{run['id']}", json={"status": "failed"})
    r = translate(client, run["id"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == code and queue == []


def test_translate_only_needs_no_tests_and_keeps_the_default_behaviour(client, queue):
    pipeline_hooks.register_initial(queue.append)
    run = create(client, test_cases=None)
    assert translate(client, run["id"]).json()["detail"]["code"] == "no_tests" and queue == []
    assert client.post(f"/api/runs/{run['id']}/translate", json={"verify": False}).status_code == 202
    assert queue == [run["id"]]


def test_a_translate_only_job_stops_after_translating(client):
    """The real worker and store: nothing is executed and the job is not submitted again."""
    from app.pipeline.contracts import Modernization
    from app.pipeline.integration import PipelineService
    from app.pipeline_runtime.store import SqliteRunStore
    from app.pipeline_runtime.worker import PipelineWorker

    class Gemini:
        def generate(self, prompt, schema, **kwargs):
            return Modernization(explanation="e", candidate="print(1)\n", rules=())

    pipeline_hooks.clear()
    jobs = []
    pipeline_hooks.register_initial(jobs.append)
    run = create(client, cobol_source="IDENTIFICATION DIVISION.\nPROGRAM-ID. A.\nPROCEDURE DIVISION.\n    DISPLAY 1.\n", test_cases=None)
    client.post(f"/api/runs/{run['id']}/translate", json={"verify": False})
    pipeline_hooks.clear()

    store = SqliteRunStore()
    assert store.recover() == [run["id"]] and store.queued_action(run["id"]) == "translate"  # survives a restart

    def never(*args, **kwargs):
        raise AssertionError("translate-only must not execute anything")
    worker = PipelineWorker(PipelineService(store=store, gemini=Gemini(), execute=never), store)
    worker._run(run["id"])

    after = client.get(f"/api/runs/{run['id']}").json()
    assert after["status"] == "pending" and after["progress"]["stage"] == "translated", after["progress"]
    assert after["python_source"] == "print(1)\n" and after["verification"] is None
    assert not worker._waiting  # not resubmitted


def test_editing_a_translated_run_without_tests_does_not_queue_or_fail_it(client, queue):
    run = create(client, python_source="print(1)\n", test_cases=[])
    reverified = []
    pipeline_hooks.register_reverify(reverified.append)
    with db.connect() as c:  # the state the translate-only job leaves behind
        c.execute("UPDATE runs SET progress = ? WHERE id = ?", ('{"stage": "translated", "message": ""}', run["id"]))
    r = client.post(f"/api/runs/{run['id']}/candidate", json={"python_source": "print(2)\n", "editor": "dev"})
    assert r.status_code == 200, r.text
    assert r.json()["reverification"] == "no_tests"
    assert r.json()["run"]["status"] == "pending"
    assert r.json()["run"]["progress"]["stage"] == "translated"
    assert not reverified


def test_a_failed_translation_is_retried_on_the_same_run_with_the_same_inputs(client):
    """Both models fail and nothing is claimed; the retry reuses the run and its tests."""
    from types import SimpleNamespace

    from app.pipeline.integration import PipelineService
    from app.pipeline.intelligence import GoogleGeminiGateway
    from app.pipeline_runtime.store import SqliteRunStore
    from app.pipeline_runtime.worker import PipelineWorker

    class Overloaded(Exception):
        code, status = 503, "UNAVAILABLE"

    asked, healthy = [], []

    def generate_content(**kwargs):
        asked.append(kwargs["model"])
        if not healthy:
            raise Overloaded()
        return SimpleNamespace(text='{"explanation": "e", "candidate": "print(1)\\n", "rules": []}',
                               usage_metadata=SimpleNamespace(total_token_count=20))

    gemini = GoogleGeminiGateway(model="primary-model", sleep=lambda _: None,
                                 client=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    cobol = "IDENTIFICATION DIVISION.\nPROGRAM-ID. A.\nPROCEDURE DIVISION.\n    DISPLAY 1.\n"
    jobs = []
    pipeline_hooks.clear()
    # nothing registered yet, so creating the run does not queue it
    run = create(client, cobol_source=cobol)
    store = SqliteRunStore()
    worker = PipelineWorker(PipelineService(store=store, gemini=gemini, execute=None), store)

    def attempt():
        pipeline_hooks.clear()
        pipeline_hooks.register_initial(jobs.append)
        assert client.post(f"/api/runs/{run['id']}/translate", json={"verify": False}).status_code == 202
        pipeline_hooks.clear()
        worker._run(run["id"])
        return client.get(f"/api/runs/{run['id']}").json()

    failed = attempt()
    assert asked == ["primary-model", "gemini-3.1-flash-lite"]  # one retry, then it stops
    assert failed["status"] == "failed" and failed["python_source"] is None
    assert "IntelligenceError: transient" in failed["progress"]["message"]

    healthy.append(True)
    after = attempt()
    assert after["progress"]["stage"] == "translated" and after["python_source"] == "print(1)\n", after["progress"]
    assert after["cobol_source"] == cobol and after["test_cases"] == run["test_cases"]
    assert [r["id"] for r in client.get("/api/runs").json()] == [run["id"]]
