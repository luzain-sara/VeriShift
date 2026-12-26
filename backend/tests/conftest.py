import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _no_live_gemini(monkeypatch):
    """The app starts the pipeline when these are set; tests must never reach real Gemini."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)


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


# ---- execution-kind labels: every test is tagged so results can be reported by kind ----
#   real_docker : requires a real Docker daemon (skipped when unavailable)
#   mock_docker : exercises the executor with a FAKE docker runner
#   no_docker   : no execution at all (models, SQLite, API, docs)
REAL = {"test_docker_integration.py"}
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
