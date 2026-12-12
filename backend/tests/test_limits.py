"""Request limits and container concurrency — MOCKED Docker."""
import subprocess
import threading
import time
from app.config import settings
from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase
from tests.fakedocker import FakeBatchDocker


def test_estimate_seconds():
    assert sandbox.estimate_seconds("isolated", 10, 5) == 50
    assert sandbox.estimate_seconds("batch", 10, 5) == settings.compile_timeout_seconds + 60


def test_request_over_limit_rejected(client):
    body = {"language": "python", "source": "x", "timeout_seconds": 60,
            "test_cases": [{"id": str(i)} for i in range(11)]}  # 660s > 600s
    r = client.post("/api/execute", json=body)
    assert r.status_code == 422 and "limit" in r.json()["detail"]


def test_concurrency_never_exceeds_limit(monkeypatch):
    monkeypatch.setattr(sandbox, "_container_slots", threading.BoundedSemaphore(2))
    active, peak, lock = [0], [0], threading.Lock()

    def slow(cmd, **kw):
        with lock:
            active[0] += 1; peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    ts = [threading.Thread(target=sandbox.run_case,
                           args=(Language.python, "x", TestCase(id=str(i))), kwargs={"runner": slow})
          for i in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert peak[0] == 2


def test_busy_sandbox_reports_infra_error(monkeypatch):
    sem = threading.BoundedSemaphore(1); sem.acquire()
    monkeypatch.setattr(sandbox, "_container_slots", sem)
    monkeypatch.setattr(settings, "container_queue_timeout_seconds", 0.01)
    r = sandbox.run_case(Language.python, "x", TestCase(id="t"),
                         runner=lambda c, **k: subprocess.CompletedProcess(c, 0, b"", b""))
    assert r.status == ExecStatus.infra_error and "slot" in r.stderr


def test_execute_api_batch_mode_mocked(client, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", FakeBatchDocker())
    r = client.post("/api/execute", json={"language": "cobol", "source": "X", "mode": "batch",
                                          "test_cases": [{"id": "a"}, {"id": "b"}]})
    j = r.json()
    assert r.status_code == 200 and j["mode"] == "batch" and j["compile"]["status"] == "ok"
    assert [x["execution_mode"] for x in j["results"]] == ["mock", "mock"]


def test_execute_api_legacy_shape_unchanged(client, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER",
                        lambda c, **k: subprocess.CompletedProcess(c, 0, b"HELLO\n", b""))
    r = client.post("/api/execute", json={"language": "python", "source": "x",
                                          "test_cases": [{"id": "a", "stdin": "W"}]})
    j = r.json()
    assert j["mode"] == "isolated" and j["compile"] is None
    res = j["results"][0]
    for k in ("test_case_id", "status", "exit_code", "stdout", "stderr", "output_files", "duration_ms"):
        assert k in res
    assert res["stdout"] == "HELLO\n" and res["execution_mode"] == "mock"
