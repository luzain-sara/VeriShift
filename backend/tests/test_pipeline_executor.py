"""SandboxExecutor: the pipeline's Executor on the real sandbox code, with MOCKED Docker."""
import subprocess
import threading
import time

import pytest

from app.pipeline.contracts import ON_RESULT
from app.config import settings
from app.executor import sandbox
from app.pipeline_runtime.executor import SandboxExecutor
from app.pipeline.contracts import Budget, BudgetExceeded, Executor
from app.pipeline.verification import execute_checked
from app.schemas import ExecStatus, ExecuteRequest, TestCase
from tests.fakedocker import FakeBatchDocker, overran, ran

execute = SandboxExecutor()


def request(ids="ab", language="python", **kw):
    return ExecuteRequest(language=language, source="x", test_cases=[TestCase(id=i, stdin=i) for i in ids], **kw)


@pytest.fixture
def docker(monkeypatch):
    """Records `docker run` calls; replies through ran() so the marker protocol applies."""
    calls = []

    def runner(cmd, **kw):
        if cmd[1] != "run":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        calls.append((cmd, kw))
        return ran(cmd, out=b"out:" + kw["input"])
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", runner)
    return calls


def test_isolated_request_runs_one_container_per_case_in_order(docker):
    assert isinstance(execute, Executor)
    budget = Budget()
    r = execute_checked(request("abc"), execute=execute, budget=budget)
    assert [(x.test_case_id, x.stdout, x.status, x.execution_mode) for x in r.results] == \
        [(i, f"out:{i}", ExecStatus.ok, "mock") for i in "abc"]
    assert r.mode == "isolated" and r.compile is None and len(docker) == 3
    assert budget.used["executions"] == 3  # charged once, not again by execute_checked


def test_budget_is_reserved_before_anything_runs(docker):
    budget = Budget(max_executions=1)
    with pytest.raises(BudgetExceeded):
        execute(request("ab"), budget=budget)
    assert not docker and budget.used.get("executions", 0) == 0


@pytest.mark.parametrize("asked,case_timeout,expected", [(3.0, 10.0, 3.0), (20.0, 4.0, 4.0), (None, 60.0, 10.0)])
def test_smallest_time_limit_wins(docker, asked, case_timeout, expected):
    execute(request("a", timeout_seconds=asked), budget=Budget(case_timeout=case_timeout))
    assert docker[0][1]["timeout"] == pytest.approx(expected)


def test_wall_budget_stops_between_cases_and_is_not_reported_as_a_result(monkeypatch):
    now, runs = [0.0], []
    monkeypatch.setattr(settings, "max_concurrent_containers", 1)  # one slot, so the cases follow each other

    def runner(cmd, **kw):
        runs.append(kw["timeout"])
        now[0] += 4
        return ran(cmd)
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", runner)
    with pytest.raises(BudgetExceeded):
        execute(request("abcd"), budget=Budget(wall_seconds=7, case_timeout=5, clock=lambda: now[0]))
    assert runs == [5, 3]  # the second case only got what was left; the third never started


def test_cases_share_the_sandbox_slots_keep_their_order_and_are_reported_as_they_finish(monkeypatch):
    lock, running, peak, heard = threading.Lock(), [0], [0], []

    def runner(cmd, **kw):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1
        return ran(cmd)
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", runner)
    monkeypatch.setattr(settings, "max_concurrent_containers", 2)
    token = ON_RESULT.set(lambda language, result: heard.append((threading.current_thread(), result.test_case_id)))
    try:
        response = execute(request("abcd"), budget=Budget())
    finally:
        ON_RESULT.reset(token)
    assert [r.test_case_id for r in response.results] == list("abcd")
    assert peak[0] <= 2 and sorted(case for _, case in heard) == list("abcd")
    assert {thread for thread, _ in heard} == {threading.current_thread()}


def test_batch_mode_is_honoured(monkeypatch):
    fake = FakeBatchDocker()
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", fake)
    budget = Budget()
    r = execute_checked(request("ab", "cobol", mode="batch"), execute=execute, budget=budget)
    assert r.mode == "batch" and r.compile.status == "ok" and fake.runs == 3
    assert budget.used["executions"] == 2


def test_failures_come_back_unchanged(monkeypatch):
    def runner(cmd, **kw):
        if cmd[1] != "run":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        if kw["input"] == b"a":
            raise overran(cmd)
        return ran(cmd, rc=3, err=b"boom")
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", runner)
    r = execute(request("ab"), budget=Budget())
    assert [(x.status, x.exit_code, x.stderr) for x in r.results] == \
        [(ExecStatus.timeout, None, ""), (ExecStatus.runtime_error, 3, "boom")]


def test_missing_docker_is_an_infra_error_not_a_mock(monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
    monkeypatch.setattr(sandbox.settings, "docker_bin", "verishift-no-such-docker-binary")
    r = execute(request("a"), budget=Budget())
    assert r.results[0].status == ExecStatus.infra_error and r.results[0].execution_mode == "docker"
