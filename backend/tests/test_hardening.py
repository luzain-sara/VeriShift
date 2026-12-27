"""Execution-safety hardening — MOCKED Docker. These check the host-side logic
(limits, cleanup ordering, temp dirs, report rules). They do NOT prove the
in-container shell limits work; that needs the real-Docker tests."""
import copy
import subprocess
import threading
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import settings
from app.executor import sandbox
from app.reports import VerificationReport
from app.samples.sample_reports import sample_evidence
from app.schemas import ExecStatus, Language, TestCase
from tests.fakedocker import FakeBatchDocker, overran, ran, volume


def ok_runner(write=None, seen=None):
    def run(cmd, **kw):
        if cmd[1] in ("kill", "rm"):
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        w = volume(cmd)
        if seen is not None:
            seen.append(w)
        for k, v in (write or {}).items():
            (w / k).write_bytes(v)
        return ran(cmd)
    return run


# ---------- in-container output bounding (script content only) ----------

def test_isolated_script_bounds_stdout_stderr_and_compiler_output():
    lim = settings.max_output_bytes + 1
    for lang in Language:
        script = sandbox.build_isolated_script(lang)
        assert f"| head -c {lim}" in script and f"head -c {lim} /tmp/e >&2" in script
    assert f"head -c {lim} /tmp/cerr" in sandbox.build_isolated_script(Language.cobol)


# ---------- output-file limits ----------

def test_output_file_per_file_limit(monkeypatch):
    monkeypatch.setattr(settings, "max_output_bytes", 8)
    r = sandbox.run_case(Language.python, "x", TestCase(id="t", output_files=["A"]),
                         runner=ok_runner({"A": b"0123456789"}))
    assert r.output_files["A"] == "01234567" and r.truncated


def test_output_file_aggregate_limit(monkeypatch):
    monkeypatch.setattr(settings, "max_output_bytes", 100)
    monkeypatch.setattr(settings, "max_output_files_total_bytes", 10)
    r = sandbox.run_case(Language.python, "x", TestCase(id="t", output_files=["A", "B", "C"]),
                         runner=ok_runner({"A": b"123456", "B": b"abcdef", "C": b"zz"}))
    assert r.output_files["A"] == "123456"
    assert r.output_files["B"] == "abcd" and r.output_files["C"] == ""
    assert r.truncated
    assert sum(len(v) for v in r.output_files.values()) <= 10


def test_output_files_within_limits_not_truncated():
    r = sandbox.run_case(Language.python, "x", TestCase(id="t", output_files=["A", "missing"]),
                         runner=ok_runner({"A": b"rec\n"}))
    assert r.output_files == {"A": "rec\n"} and not r.truncated


def test_batch_output_file_aggregate_limit(monkeypatch):
    monkeypatch.setattr(settings, "max_output_files_total_bytes", 5)
    fake = FakeBatchDocker(cases={0: (0, "", "", {"A": "1234", "B": "5678"})})
    b = sandbox.run_batch(Language.python, "x", [TestCase(id="t", output_files=["A", "B"])], runner=fake)
    assert b.results[0].output_files == {"A": "1234", "B": "5"} and b.results[0].truncated


def test_too_many_output_files_rejected_before_docker(monkeypatch):
    monkeypatch.setattr(settings, "max_output_files", 2)
    calls = []
    runner = lambda c, **k: calls.append(c) or subprocess.CompletedProcess(c, 0, b"", b"")
    case = TestCase(id="t", output_files=["A", "B", "C"])
    assert sandbox.run_case(Language.python, "x", case, runner=runner).status == ExecStatus.infra_error
    b = sandbox.run_batch(Language.python, "x", [case], runner=runner)
    assert b.results[0].status == ExecStatus.infra_error and not calls


# ---------- timeout and container cleanup ----------

def test_timeout_stops_container_while_slot_still_held(monkeypatch):
    sem = threading.BoundedSemaphore(1)
    monkeypatch.setattr(sandbox, "_container_slots", sem)
    held_during_kill = []

    def runner(cmd, **kw):
        if cmd[1] == "kill":
            got = sem.acquire(blocking=False)
            held_during_kill.append(not got)
            if got:
                sem.release()
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        raise overran(cmd)
    r = sandbox.run_case(Language.python, "x", TestCase(id="t"), timeout=1, runner=runner)
    assert r.status == ExecStatus.timeout and held_during_kill == [True]
    assert sem.acquire(blocking=False)  # released afterwards


def test_kill_failure_falls_back_to_rm_and_never_raises():
    calls = []

    def runner(cmd, **kw):
        calls.append(cmd[1])
        if cmd[1] == "kill":
            raise subprocess.TimeoutExpired(cmd, 10)   # kill itself hangs
        if cmd[1] == "rm":
            return subprocess.CompletedProcess(cmd, 1, b"", b"no such container")
        raise overran(cmd)
    r = sandbox.run_case(Language.python, "x", TestCase(id="t"), timeout=1, runner=runner)
    assert r.status == ExecStatus.timeout and calls == ["run", "kill", "rm"]


def test_batch_timeout_stops_container():
    fake = FakeBatchDocker(timeout_after=0)
    b = sandbox.run_batch(Language.python, "x", [TestCase(id="a")], runner=fake)
    assert b.results[0].status == ExecStatus.timeout and fake.calls[-1][1] == "kill"


# ---------- temp directory cleanup ----------

@pytest.mark.parametrize("scenario", ["ok", "timeout", "crash"])
def test_isolated_temp_dir_removed(scenario):
    seen = []

    def runner(cmd, **kw):
        if cmd[1] in ("kill", "rm"):
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        seen.append(volume(cmd))
        assert seen[-1].exists()
        if scenario == "timeout":
            raise subprocess.TimeoutExpired(cmd, 1)
        if scenario == "crash":
            raise RuntimeError("unexpected")
        return ran(cmd)
    if scenario == "crash":
        with pytest.raises(RuntimeError):
            sandbox.run_case(Language.python, "x", TestCase(id="t", files={"IN": "x"}), runner=runner)
    else:
        sandbox.run_case(Language.python, "x", TestCase(id="t", files={"IN": "x"}), runner=runner)
    assert seen and not seen[0].exists()


def test_batch_temp_dir_and_case_dirs_removed():
    seen = []

    def runner(cmd, **kw):
        seen.append(volume(cmd))
        return FakeBatchDocker()(cmd, **kw)
    sandbox.run_batch(Language.cobol, "X", [TestCase(id="a"), TestCase(id="b")], runner=runner)
    assert seen and not seen[0].exists()


# ---------- truncation / failed executions can never be a verification match ----------

def _case0():
    return copy.deepcopy(sample_evidence(1)["verification"])


@pytest.mark.parametrize("side,field,value", [
    ("cobol", "truncated", True), ("python", "truncated", True),
    ("python", "status", "timeout"), ("cobol", "status", "infra_error"),
    ("python", "status", "compile_error"), ("python", "status", "runtime_error")])
def test_match_rejected_for_truncated_or_failed_execution(side, field, value):
    v = _case0()
    v["cases"][0][side][field] = value
    with pytest.raises(ValidationError):
        VerificationReport.model_validate(v)


def test_truncated_verdict_is_allowed_and_not_counted_as_match():
    v = _case0()
    c = v["cases"][0]
    c["python"]["truncated"] = True
    c["verdict"] = "truncated"
    v["matched"] -= 1; v["errored"] += 1
    VerificationReport.model_validate(v)


def test_leftover_processes_are_killed_only_inside_the_sandbox():
    """An unguarded kill -1 in a host shell would hit every process of the user."""
    for language in Language:
        script = sandbox.build_isolated_script(language)
        assert script.count("kill ") == 1 and sandbox._KILL_LEFTOVERS in script
    assert sandbox._KILL_LEFTOVERS.startswith('if [ "$(cat /proc/1/comm 2>/dev/null)" = timeout ] && '
                                              '[ "$(id -u)" = 10001 ]; then kill ')
