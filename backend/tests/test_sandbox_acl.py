"""Writable sandbox folders on Linux (access lists), cleanup, and unreadable outputs — MOCKED.
setfacl and Docker are both faked here; the real behaviour is checked by the real-Docker tests."""
import os
import subprocess

import pytest

from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase
from tests.fakedocker import FakeBatchDocker, ran, volume

PY, COBOL = Language.python, Language.cobol


def proc(cmd, rc=0, out=b"", err=b""):
    return ran(cmd, rc, out, err) if cmd[1] == "run" else subprocess.CompletedProcess(cmd, 0, b"", b"")


@pytest.fixture
def acl(monkeypatch):
    """Pretend we are on Linux with the real runner; record every setfacl call."""
    calls = []
    monkeypatch.setattr(sandbox, "_acl_needed", lambda mode: True)
    monkeypatch.setattr(sandbox, "_find_setfacl", lambda: "/usr/bin/setfacl")
    if not hasattr(os, "getuid"):
        monkeypatch.setattr(sandbox.os, "getuid", lambda: 1000, raising=False)
    state = {"rc": 0, "err": b""}

    def fake(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, state["rc"], b"", state["err"])
    monkeypatch.setattr(sandbox, "ACL_RUNNER", fake)
    return calls, state


def test_case_folder_and_its_input_files_are_granted_without_following_links(acl):
    calls, _ = acl
    seen = []
    case = TestCase(id="t", files={"in.txt": "a", "b.dat": "b"})
    r = sandbox.run_case(PY, "x", case, runner=lambda c, **k: seen.append(c) or proc(c))
    assert r.status == ExecStatus.ok
    # Windows may give setfacl the short 8.3 form of the temp folder and volume() the long one.
    def real(path):
        return os.path.normcase(os.path.realpath(path))
    assert calls[0][:-1] == ["/usr/bin/setfacl", "-P", "-m", f"u:10001:rwx,d:u:{os.getuid()}:rwx"]
    assert real(calls[0][-1]) == real(volume(seen[0]))
    assert calls[1][:4] == ["/usr/bin/setfacl", "-P", "-m", "u:10001:rw"]
    assert sorted(os.path.basename(p) for p in calls[1][4:]) == ["b.dat", "in.txt"]
    assert not any(a in ("-R", "--recursive") for c in calls for a in c)
    assert all("src" not in os.path.basename(c[-1]) for c in calls)  # /src is never granted


def test_batch_grants_the_build_folder_and_each_case_folder(acl):
    calls, _ = acl
    b = sandbox.run_batch(COBOL, "X", [TestCase(id="a"), TestCase(id="b")], runner=FakeBatchDocker())
    assert b.compile.status == "ok" and all(r.status == ExecStatus.ok for r in b.results)
    granted = [os.path.basename(c[-1]) for c in calls]
    assert granted == ["build", "c00000", "c00001"]


@pytest.mark.parametrize("mode", ["isolated", "batch"])
def test_missing_setfacl_is_an_infra_error_and_nothing_runs(acl, monkeypatch, mode):
    monkeypatch.setattr(sandbox, "_find_setfacl", lambda: None)
    seen = []
    runner = lambda c, **k: seen.append(c) or proc(c)
    if mode == "isolated":
        r = sandbox.run_case(PY, "x", TestCase(id="t"), runner=runner)
        status, msg = r.status, r.stderr
        assert status == ExecStatus.infra_error
    else:
        b = sandbox.run_batch(COBOL, "X", [TestCase(id="t")], runner=runner)
        status, msg = b.compile.status, b.compile.stderr
        assert status == "infra_error"
    assert "setfacl was not found" in msg and "acl" in msg
    assert not [c for c in seen if c[1] == "run"]


@pytest.mark.parametrize("mode", ["isolated", "batch"])
def test_failing_setfacl_is_an_infra_error_not_a_program_error(acl, mode):
    _, state = acl
    state.update(rc=1, err=b"Operation not supported")
    if mode == "isolated":
        r = sandbox.run_case(PY, "x", TestCase(id="t"), runner=lambda c, **k: proc(c))
        assert r.status == ExecStatus.infra_error and "Operation not supported" in r.stderr
    else:
        b = sandbox.run_batch(PY, "x", [TestCase(id="t")], runner=lambda c, **k: proc(c))
        assert b.compile.status == "infra_error" and "Operation not supported" in b.compile.stderr


def test_setfacl_that_raises_is_an_infra_error(acl, monkeypatch):
    def boom(cmd, **kw):
        raise OSError("exec failed")
    monkeypatch.setattr(sandbox, "ACL_RUNNER", boom)
    r = sandbox.run_case(PY, "x", TestCase(id="t"), runner=lambda c, **k: proc(c))
    assert r.status == ExecStatus.infra_error and "exec failed" in r.stderr


def test_a_link_among_the_targets_is_refused(acl, tmp_path):
    calls, _ = acl
    (tmp_path / "real").write_text("x")
    try:
        os.symlink(tmp_path / "real", tmp_path / "in.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    with pytest.raises(sandbox.SandboxSetupError, match="link"):
        sandbox._grant_writable(tmp_path, ["in.txt"])
    assert calls == []


def test_no_access_lists_without_the_real_runner_on_linux():
    assert not sandbox._acl_needed("mock")
    assert sandbox._acl_needed("docker") == sandbox.sys.platform.startswith("linux")


def test_cleanup_container_keeps_every_restriction(acl, monkeypatch):
    seen = []
    real = sandbox.shutil.rmtree
    state = {"first": True}

    def stubborn(path, ignore_errors=False, onerror=None):
        if state["first"]:  # the backend cannot delete what the program locked
            state["first"] = False
            return
        real(path, ignore_errors=ignore_errors, onerror=onerror)
    monkeypatch.setattr(sandbox.shutil, "rmtree", stubborn)
    r = sandbox.run_case(PY, "x", TestCase(id="t"), runner=lambda c, **k: seen.append(c) or proc(c))
    assert r.status == ExecStatus.ok
    run, cleanup = seen[0], seen[-1]
    assert cleanup[-1] == sandbox._CLEANUP_SCRIPT
    expected = sandbox.build_docker_cmd(PY, volume(cleanup), "NAME")
    def shape(cmd):  # the same flags, apart from the random container name
        return [("NAME" if a.startswith("verishift-") and len(a) == 22 else a) for a in cmd[:-1]]
    assert shape(cleanup) == shape(expected)
    for flag in ("--read-only", "--cap-drop", "--network", "--user", "--security-opt", "--memory", "--pids-limit"):
        assert flag in " ".join(cleanup)
    assert volume(cleanup) == volume(run)
    assert not volume(run).parent.exists()  # emptied, then removed


def test_no_cleanup_container_when_the_folder_is_already_gone(acl):
    seen = []
    sandbox.run_case(PY, "x", TestCase(id="t"), runner=lambda c, **k: seen.append(c) or proc(c))
    assert [c for c in seen if c[1] == "run" and c[-1] == sandbox._CLEANUP_SCRIPT] == []


@pytest.mark.parametrize("mode", ["isolated", "batch"])
def test_a_declared_output_that_exists_but_is_unreadable_is_reported(mode):
    def runner(cmd, **kw):
        if cmd[1] == "run":
            (volume(cmd) / "OUT").mkdir()  # exists, but is not a file
            (volume(cmd) / "GOOD").write_text("ok")
        return proc(cmd)
    case = TestCase(id="t", output_files=["OUT", "GOOD", "NEVER"])
    if mode == "isolated":
        r = sandbox.run_case(PY, "x", case, runner=runner)
    else:
        r = sandbox.run_batch(PY, "x", [case], runner=runner).results[0]
    assert r.status == ExecStatus.infra_error
    assert r.output_files == {"GOOD": "ok"}
    assert "declared output file 'OUT' exists but could not be read" in r.stderr
    assert "NEVER" not in r.stderr  # a file that was never written is not a problem
