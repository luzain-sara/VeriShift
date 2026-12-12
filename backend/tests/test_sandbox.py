"""Unit tests for the sandbox executor with a FAKE docker runner.
These check command construction and result classification only; they do
not prove containers run. See test_docker_integration.py for that."""
import subprocess
from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase
from tests.fakedocker import not_started, ran


def fake(rc=0, out=b"", err=b"", raise_timeout=False, write=None, started=True):
    calls = []

    def runner(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "kill":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        if raise_timeout:
            raise subprocess.TimeoutExpired(cmd, 1)
        if write:
            vol = cmd[cmd.index("-v") + 1].rsplit(":/work", 1)[0]
            for k, v in write.items():
                with open(f"{vol}/{k}", "w", newline="") as fh:
                    fh.write(v)
        return ran(cmd, rc, out, err) if started else not_started(cmd, rc, err)
    return runner, calls


def test_hardening_flags_present():
    runner, calls = fake(out=b"HELLO X\n")
    r = sandbox.run_case(Language.python, "print(1)", TestCase(id="t1", stdin="X"), runner=runner)
    assert r.status == ExecStatus.ok and r.stdout == "HELLO X\n"
    cmd = calls[0]
    for flag in ["--network", "none", "--cap-drop", "ALL", "--read-only",
                 "no-new-privileges", "--pids-limit", "--memory"]:
        assert flag in cmd
    assert "-e" not in cmd and "--env" not in cmd  # no secrets passed in


def test_cobol_compile_error():
    runner, _ = fake(rc=sandbox.COMPILE_FAIL_EXIT, err=b"syntax error")
    r = sandbox.run_case(Language.cobol, "BAD", TestCase(id="t"), runner=runner)
    assert r.status == ExecStatus.compile_error and "syntax" in r.stderr


def test_runtime_error_and_infra_error():
    runner, _ = fake(rc=1)
    assert sandbox.run_case(Language.python, "x", TestCase(id="t"), runner=runner).status == ExecStatus.runtime_error
    runner, _ = fake(rc=125, err=b"Unable to find image", started=False)
    assert sandbox.run_case(Language.python, "x", TestCase(id="t"), runner=runner).status == ExecStatus.infra_error


def test_timeout_kills_container():
    runner, calls = fake(raise_timeout=True)
    r = sandbox.run_case(Language.python, "while 1: pass", TestCase(id="t"), timeout=1, runner=runner)
    assert r.status == ExecStatus.timeout
    assert calls[-1][1] == "kill"


def test_output_files_collected():
    runner, _ = fake(write={"out.dat": "0001 100.00\n"})
    r = sandbox.run_case(Language.cobol, "x", TestCase(id="t", output_files=["out.dat"]), runner=runner)
    assert r.output_files == {"out.dat": "0001 100.00\n"}


def test_path_traversal_rejected():
    runner, calls = fake()
    r = sandbox.run_case(Language.python, "x", TestCase(id="t", files={"../evil": "x"}), runner=runner)
    assert r.status == ExecStatus.infra_error and not calls
