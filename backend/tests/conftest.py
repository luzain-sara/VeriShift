import threading

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _no_live_gemini(monkeypatch):
    """The app starts the pipeline when these are set; tests must never reach real Gemini."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_FALLBACK_MODEL", raising=False)


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def docker_mode(monkeypatch):
    """Label the FAKE runner's results as Docker. Mock evidence cannot be approved, so tests of
    approval need this; only test_docker_integration.py shows that real execution is approvable."""
    from app.executor import sandbox
    monkeypatch.setattr(sandbox, "_resolve", lambda runner: (runner or sandbox.DEFAULT_RUNNER, "docker"))


@pytest.fixture
def settled(monkeypatch):
    """wait() returns once a run is published, but the worker then settles it, and would undo a write
    made in between. Call settled() once per pipeline job before writing to the run directly."""
    from app.pipeline_runtime.store import SqliteRunStore
    finished, real = threading.Semaphore(0), SqliteRunStore.settle

    def settle(store, run_id, reason):
        try:
            return real(store, run_id, reason)
        finally:
            finished.release()

    monkeypatch.setattr(SqliteRunStore, "settle", settle)

    def wait_for_worker():
        assert finished.acquire(timeout=20)

    return wait_for_worker


def approval(api, rid, **extra) -> dict:
    """An approve request naming the run's current candidate, as a reviewer's client sends it."""
    from app.governance import sha
    run = api.get(f"/api/runs/{rid}").json()
    source = run["python_source"]
    assert source is not None, "give the run a candidate, or the request tests a wrong hash instead"
    return {"reviewer": "r", "decision": "approve", "expected_candidate_sha256": sha(source),
            "expected_evidence_revision": run["trust"]["evidence_revision"]} | extra


# ---- execution-kind labels: every test is tagged so results can be reported by kind ----
#   real_docker : requires a real Docker daemon (skipped when unavailable)
#   mock_docker : exercises the executor with a FAKE docker runner
#   no_docker   : no execution at all (models, SQLite, API, docs)
REAL = {"test_docker_integration.py", "test_multifile_docker.py", "test_banking_repair_docker.py"}
MOCK = {"test_sandbox.py", "test_batch.py", "test_limits.py", "test_hardening.py",
        "test_sandbox_security.py", "test_pipeline_executor.py", "test_pipeline_runtime.py"}


def pytest_configure(config):
    for m, d in (("real_docker", "needs a real Docker daemon"),
                 ("mock_docker", "uses a fake docker runner"),
                 ("no_docker", "no execution")):
        config.addinivalue_line("markers", f"{m}: {d}")


def pytest_collection_modifyitems(items):
    import pytest
    for item in items:
        if any(item.get_closest_marker(k) for k in ("real_docker", "mock_docker", "no_docker")):
            continue  # explicitly labelled test
        name = item.path.name
        kind = "real_docker" if name in REAL else "mock_docker" if name in MOCK else "no_docker"
        item.add_marker(getattr(pytest.mark, kind))
