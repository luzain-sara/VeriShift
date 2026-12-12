import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    from app.main import app
    with TestClient(app) as c:
        yield c


# ---- execution-kind labels: every test is tagged so results can be reported by kind ----
#   real_docker : requires a real Docker daemon (skipped when unavailable)
#   mock_docker : exercises the executor with a FAKE docker runner
#   no_docker   : no execution at all (models, SQLite, API, docs)
REAL = {"test_docker_integration.py"}
MOCK = {"test_sandbox.py", "test_batch.py", "test_limits.py", "test_hardening.py",
        "test_sandbox_security.py"}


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
