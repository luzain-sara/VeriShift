"""SqliteRunStore: the pipeline's RunStore on real SQLite, with the PATCH endpoint's rules."""
import threading

import pytest
from fastapi import HTTPException

from app.pipeline.contracts import RunStore
from app.pipeline.orchestration import PipelineConflict
from app.pipeline_runtime.store import SqliteRunStore
from app.samples.sample_reports import SAMPLE_COBOL, SAMPLE_PYTHON, sample_evidence
from app.schemas import RunResultsUpdate, RunStatus

store = SqliteRunStore()


@pytest.fixture
def rid(client):
    return client.post("/api/runs", json={
        "name": "t", "cobol_source": SAMPLE_COBOL, "python_source": SAMPLE_PYTHON,
        "test_cases": [{"id": "a", "stdin": "1\n"}]}).json()["id"]


def test_satisfies_the_protocol_and_matches_the_api(client, rid):
    assert isinstance(store, RunStore)
    served = client.get(f"/api/runs/{rid}").json()
    derived = {key: served.pop(key) for key in ("trust", "source_files")}  # added for API readers only
    assert all(value is not None for value in derived.values())
    assert store.get(rid).model_dump(mode="json") == served


def test_missing_run_raises(client):
    with pytest.raises(HTTPException, match="404"):
        store.get(999)
    with pytest.raises(HTTPException, match="404"):
        store.update(999, RunResultsUpdate(status="running"))


def test_omitted_fields_are_kept_and_explicit_none_clears(client, rid):
    store.update(rid, RunResultsUpdate(status="running", evidence=sample_evidence(rid)))
    run = store.update(rid, RunResultsUpdate(progress={"stage": "comparing"}))
    assert run.evidence and run.status == RunStatus.running and run.python_source == SAMPLE_PYTHON
    assert run.progress.stage == "comparing" and run.progress.updated_at
    run = store.update(rid, RunResultsUpdate(evidence=None))
    assert run.evidence is None and run.progress.stage == "comparing"


def test_same_rejections_as_the_endpoint_and_nothing_is_written(client, rid):
    bad = sample_evidence(rid) | {"execution_mode": "invented"}
    before = store.get(rid)
    with pytest.raises(HTTPException, match="422"):
        store.update(rid, RunResultsUpdate(status="running", evidence=bad))
    assert client.patch(f"/api/runs/{rid}", json={"status": "running", "evidence": bad}).status_code == 422
    assert store.get(rid) == before
    store.update(rid, RunResultsUpdate(status="completed"))
    with pytest.raises(HTTPException, match="409"):
        store.update(rid, RunResultsUpdate(status="failed", python_source="x"))
    assert client.patch(f"/api/runs/{rid}", json={"status": "failed"}).status_code == 409
    assert store.get(rid).python_source == SAMPLE_PYTHON


def test_candidate_written_while_running_does_not_reset_the_run(client, rid):
    store.update(rid, RunResultsUpdate(status="running"))
    run = store.update(rid, RunResultsUpdate(python_source="y = 1\n"))
    assert run.status == RunStatus.running and run.python_source == "y = 1\n"


def test_writes_from_many_threads(client, rid):
    errors = []

    def write(n):
        try:
            store.update(rid, RunResultsUpdate(progress={"stage": f"s{n}"}))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=write, args=(n,)) for n in range(12)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert not errors and store.get(rid).progress.stage.startswith("s")


def bypass(rid, column, value):
    """A write that did not go through the API (e.g. straight to SQLite)."""
    from app import db
    with db.connect() as c:
        c.execute(f"UPDATE runs SET {column} = ? WHERE id = ?", (value, rid))


def test_a_job_cannot_write_over_python_that_someone_replaced(client, rid):
    job = SqliteRunStore()
    job.begin(rid)
    job.update(rid, RunResultsUpdate(status="running"))
    job.update(rid, RunResultsUpdate(python_source="by_the_job = 1\n"))  # its own change is fine
    # The API refuses this while running; the guard is the safety net for any write that gets past it.
    assert client.patch(f"/api/runs/{rid}", json={"python_source": "by_a_person = 1\n"}).status_code == 409
    bypass(rid, "python_source", "by_a_person = 1\n")
    with pytest.raises(PipelineConflict):
        job.update(rid, RunResultsUpdate(status="completed", evidence=sample_evidence(rid)))
    run = store.get(rid)
    assert run.status == RunStatus.running and run.evidence is None and run.python_source == "by_a_person = 1\n"
    assert job.settle(rid, "x") is True
    run = store.get(rid)
    assert run.status == RunStatus.pending and run.progress.stage == "queued"


def test_a_job_cannot_write_over_test_cases_that_someone_replaced(client, rid):
    job = SqliteRunStore()
    job.begin(rid)
    job.update(rid, RunResultsUpdate(status="running"))
    mine = [{"id": "a", "stdin": "1\n"}, {"id": "g", "stdin": "2\n", "origin": "generated"}]
    job.update(rid, RunResultsUpdate(test_cases=mine))  # the job's own suite change is fine
    assert client.patch(f"/api/runs/{rid}", json={"test_cases": [{"id": "x"}]}).status_code == 409
    bypass(rid, "test_cases", '[{"id": "human", "stdin": "3\\n"}]')
    with pytest.raises(PipelineConflict):
        job.update(rid, RunResultsUpdate(status="completed", test_cases=mine))
    assert [c.id for c in store.get(rid).test_cases] == ["human"]
    assert job.settle(rid, "x") is True
    run = store.get(rid)
    assert run.status == RunStatus.pending and run.progress.stage == "queued"
