"""Sandbox security fixes — MOCKED Docker. These prove the host-side logic (name
validation, safe reads, mounts, status mapping). They do NOT prove that Docker
enforces the mounts; that needs the real-Docker tests."""
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase
from tests.fakedocker import FakeBatchDocker, mounts, not_started, overran, ran, volume

PY, COBOL = Language.python, Language.cobol


def proc(cmd, rc=0, out=b"", err=b""):
    """A container that ran, or a successful `docker kill` / `rm` / `info`."""
    return ran(cmd, rc, out, err) if cmd[1] == "run" else subprocess.CompletedProcess(cmd, 0, b"", b"")


def run_one(mode, case, runner, language=PY):
    if mode == "isolated":
        return sandbox.run_case(language, "SOURCE", case, runner=runner)
    return sandbox.run_batch(language, "SOURCE", [case], runner=runner).results[0]


both_modes = pytest.mark.parametrize("mode", ["isolated", "batch"])


# ---------- 1. file names ----------

UNSAFE = ["", ".", "..", "/etc/passwd", "../x", "a/b", "..\\x", "a\\b", "\\\\host\\share\\x",
          "C:\\x", "C:/x", "C:x", "x:stream", "a\0b", "a\nb", "a*", "x.", "x ", "...",
          "NUL", "nul.txt", "Con", "AUX.dat", "prn", "COM1", "com9.log", "LPT1", "COM\u00b9",
          "NUL .txt", "CONIN$", "conout$"]


@both_modes
@pytest.mark.parametrize("field", ["files", "output_files"])
@pytest.mark.parametrize("name", UNSAFE)
def test_unsafe_names_rejected_before_docker(mode, field, name):
    calls = []
    case = TestCase(id="t", **{field: {name: "x"} if field == "files" else [name]})
    r = run_one(mode, case, lambda c, **k: calls.append(c) or proc(c))
    assert r.status == ExecStatus.infra_error and "unsafe file name" in r.stderr and not calls


def test_absolute_host_path_is_neither_written_nor_read(tmp_path):
    target, secret = tmp_path / "written.txt", tmp_path / "secret.txt"
    secret.write_text("HOST-SECRET")
    case = TestCase(id="t", files={str(target): "x"}, output_files=[str(secret)])
    r = sandbox.run_case(PY, "x", case, runner=lambda c, **k: proc(c))
    assert r.status == ExecStatus.infra_error and r.output_files == {} and not target.exists()


@pytest.mark.parametrize("name", ["REPORT.DAT", "in.dat", ".hidden", "console.txt", "COM10", "nullable.csv",
                                  "a b.txt", "a..b", "myprogram.py", "d\u00e9bit.dat"])
def test_ordinary_names_still_accepted(name):
    assert sandbox._safe_name(name) == name


# ---------- 2. links and special files ----------

def link(path, target):
    """Symlink, or on Windows without the symlink privilege, a directory junction."""
    try:
        os.symlink(target, path, target_is_directory=Path(target).is_dir())
    except OSError:
        if os.name != "nt" or not Path(target).is_dir():
            pytest.skip("cannot create symlinks on this machine")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(path), str(target)], check=True, capture_output=True)


@both_modes
def test_output_symlink_to_host_file_not_followed(mode, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("HOST-SECRET")

    def runner(cmd, **kw):
        link(volume(cmd) / "OUT", secret)
        (volume(cmd) / "GOOD").write_text("ok")
        return proc(cmd)
    r = run_one(mode, TestCase(id="t", output_files=["OUT", "GOOD"]), runner)
    assert r.output_files == {"GOOD": "ok"}
    assert secret.read_text() == "HOST-SECRET"  # cleanup did not follow the link either


def test_output_symlink_inside_workspace_also_rejected(tmp_path):
    (tmp_path / "real").write_text("x")
    link(tmp_path / "OUT", tmp_path / "real")
    files, truncated, problems = sandbox._collect_outputs(tmp_path, ["OUT"])
    assert (files, truncated) == ({}, False)
    assert len(problems) == 1 and "'OUT' exists but could not be read" in problems[0]


def test_output_directory_junction_or_fifo_rejected(tmp_path):
    outside, work = tmp_path / "outside", tmp_path / "work"
    outside.mkdir(); work.mkdir(); (work / "DIR").mkdir()
    link(work / "LINK", outside)
    names = ["DIR", "LINK"]
    if hasattr(os, "mkfifo"):  # opening a FIFO for reading would hang the backend
        os.mkfifo(work / "FIFO"); names.append("FIFO")
    files, truncated, problems = sandbox._collect_outputs(work, names + ["MISSING"])
    assert (files, truncated) == ({}, False)
    assert len(problems) == len(names)  # each one reported; a missing file is simply not written


def test_file_swapped_between_check_and_open_is_rejected(tmp_path, monkeypatch):
    (tmp_path / "OUT").write_text("original")
    (tmp_path / "other").write_text("swapped")
    real_open = os.open
    monkeypatch.setattr(sandbox.os, "open",
                        lambda p, flags, *a, **k: real_open(tmp_path / "other", flags))
    with pytest.raises(sandbox.OutputUnreadable, match="changed while being read"):
        sandbox._read_output(tmp_path, "OUT", 100)
    monkeypatch.undo()


# ---------- 3. timeouts are decided by the host clock, not by exit codes ----------

@both_modes
@pytest.mark.parametrize("rc", [124, 137])
def test_exit_124_or_137_before_the_deadline_is_a_runtime_error(mode, rc):
    r = run_one(mode, TestCase(id="t"), lambda c, **k: proc(c, rc))
    assert r.status == ExecStatus.runtime_error and r.exit_code == rc


@both_modes
def test_deadline_is_a_timeout_and_keeps_partial_output(mode):
    def runner(cmd, **kw):
        if cmd[1] == "kill":
            return proc(cmd)
        assert kw["timeout"] == sandbox.settings.timeout_seconds
        raise overran(cmd, output=b"partial")
    r = run_one(mode, TestCase(id="t"), runner)
    assert r.status == ExecStatus.timeout and r.exit_code is None and r.stdout == "partial"


@pytest.mark.parametrize("rc", [124, 137])
def test_compiler_exit_124_or_137_before_the_deadline_is_a_compile_error(rc):
    b = sandbox.run_batch(COBOL, "X", [TestCase(id="t")], runner=FakeBatchDocker(compile_rc=rc))
    assert b.compile.status == "compile_error" and b.results[0].status == ExecStatus.compile_error


@both_modes
def test_markers_removed_from_partial_stderr_on_timeout(mode):
    def runner(cmd, **kw):
        if cmd[1] == "run":
            raise subprocess.TimeoutExpired(cmd, 1, stderr=ran(cmd, err=b"partial", finished=False).stderr)
        return proc(cmd)
    r = run_one(mode, TestCase(id="t"), runner)
    assert r.status == ExecStatus.timeout and r.stderr == "partial"


# ---------- 3b. docker failures vs program failures ----------

DOCKER_FAILURES = [(1, b"Cannot connect to the Docker daemon at tcp://x. Is the docker daemon running?"),
                   (1, b"error during connect: x"), (1, b""), (125, b""), (125, b"docker: Error response from daemon: x"),
                   (127, b"docker: Error: exec: sh: not found"), (126, b""), (0, b"")]


@both_modes
@pytest.mark.parametrize("language", list(Language))
@pytest.mark.parametrize("rc,err", DOCKER_FAILURES)
def test_docker_failure_before_start_is_infra_error(mode, language, rc, err):
    r = run_one(mode, TestCase(id="t"), lambda c, **k: not_started(c, rc, err) if c[1] == "run" else proc(c), language)
    assert r.status == ExecStatus.infra_error
    assert r.stderr == err.decode() if err else "before the program started" in r.stderr


@pytest.mark.parametrize("rc,err", DOCKER_FAILURES)
def test_docker_failure_during_cobol_compile_is_not_a_compile_error(rc, err):
    b = sandbox.run_batch(COBOL, "X", [TestCase(id="a"), TestCase(id="b")],
                          runner=lambda c, **k: not_started(c, rc, err) if c[1] == "run" else proc(c))
    assert b.compile.status == "infra_error"
    assert [r.status for r in b.results] == [ExecStatus.infra_error] * 2


@pytest.mark.parametrize("language,finished", [(PY, 1), (COBOL, 2)])  # COBOL: run 0 is the compile
def test_docker_failure_mid_batch_keeps_finished_cases_and_stops(language, finished):
    fake = FakeBatchDocker(docker_rc=1, docker_fails_from=finished)
    b = sandbox.run_batch(language, "x", [TestCase(id=i) for i in "abc"], runner=fake)
    assert [r.status for r in b.results] == [ExecStatus.ok, ExecStatus.infra_error, ExecStatus.infra_error]
    assert [r.test_case_id for r in b.results] == ["a", "b", "c"] and fake.runs == finished + 1


@both_modes
@pytest.mark.parametrize("rc,err", [(125, b"docker: Error response from daemon: x"), (125, b""), (127, b"docker: x"),
                                    (1, b"Cannot connect to the Docker daemon"), (1, b"Unable to find image"),
                                    (3, b"Traceback: boom")])
def test_program_output_cannot_forge_a_docker_failure(mode, rc, err):
    r = run_one(mode, TestCase(id="t"), lambda c, **k: proc(c, rc, b"out", err))
    assert (r.status, r.exit_code, r.stdout, r.stderr) == (ExecStatus.runtime_error, rc, "out", err.decode())


def test_forged_docker_failure_does_not_stop_later_batch_cases():
    fake = FakeBatchDocker(cases={0: (125, "", "docker: Error", {}), 1: (0, "", "Unable to find image", {})})
    b = sandbox.run_batch(PY, "x", [TestCase(id=i) for i in "abc"], runner=fake)
    assert [r.status for r in b.results] == [ExecStatus.runtime_error, ExecStatus.ok, ExecStatus.ok]


@both_modes
def test_program_printing_marker_text_changes_nothing_but_its_own_stderr(mode):
    def runner(cmd, **kw):
        name = cmd[cmd.index("--name") + 1].encode() if cmd[1] == "run" else b""
        return proc(cmd, 5, b"", name + b":finished\n" + name + b":started\nend")
    r = run_one(mode, TestCase(id="t"), runner)
    assert r.status == ExecStatus.runtime_error and r.exit_code == 5 and r.stderr.endswith(":started\nend")


@both_modes
@pytest.mark.parametrize("daemon_up,status", [(True, ExecStatus.runtime_error), (False, ExecStatus.infra_error)])
def test_missing_finished_marker_is_settled_by_asking_the_daemon(mode, daemon_up, status):
    calls = []

    def runner(cmd, **kw):
        calls.append(cmd[1])
        if cmd[1] == "run":
            return ran(cmd, 137, b"", b"docker: x", finished=False)
        return subprocess.CompletedProcess(cmd, 0 if daemon_up else 1, b"", b"")
    r = run_one(mode, TestCase(id="t"), runner)
    assert r.status == status and r.stderr == "docker: x"
    assert "info" in calls and "kill" in calls  # the container may still be running


def test_marker_text_is_not_in_the_command_itself():
    """Docker may quote the command in an error message; that must not look like a marker."""
    def runner(cmd, **kw):
        name = cmd[cmd.index("--name") + 1]
        assert f"{name}:started" not in cmd[-1] and f"{name}:finished" not in cmd[-1]
        return proc(cmd)
    for lang in Language:
        assert sandbox.run_batch(lang, "x", [TestCase(id="t")], runner=runner).results[0].status == ExecStatus.ok


# ---------- 3c. cleanup and the in-container time limit ----------

def cleanup_runner(calls, run, kill=0, rm=0):
    """`run`: exception to raise, or None for success. kill/rm: exit code or exception."""
    def runner(cmd, **kw):
        calls.append((cmd[1], cmd[cmd.index("--name") + 1] if cmd[1] == "run" else cmd[-1]))
        outcome = {"run": run, "kill": kill, "rm": rm}[cmd[1]]
        if outcome is TIMEOUT:  # the program was running when the deadline passed
            raise overran(cmd)
        if isinstance(outcome, BaseException):
            raise outcome
        return ran(cmd) if cmd[1] == "run" else subprocess.CompletedProcess(cmd, outcome, b"", b"cleanup-reason")
    return runner


TIMEOUT = subprocess.TimeoutExpired("docker", 1)


@both_modes
def test_normal_completion_needs_no_cleanup(mode):
    calls = []
    assert run_one(mode, TestCase(id="t"), cleanup_runner(calls, None)).status == ExecStatus.ok
    assert [c[0] for c in calls] == ["run"]  # `--rm` removes it


@both_modes
def test_host_timeout_stops_that_container(mode):
    calls = []
    assert run_one(mode, TestCase(id="t"), cleanup_runner(calls, TIMEOUT)).status == ExecStatus.timeout
    assert [c[0] for c in calls] == ["run", "kill"] and calls[0][1] == calls[1][1]


@both_modes
@pytest.mark.parametrize("exc", [RuntimeError("x"), OSError("pipe"), MemoryError(), KeyboardInterrupt()])
def test_exception_stops_container_and_propagates(mode, exc, monkeypatch):
    sem = threading.BoundedSemaphore(1)
    monkeypatch.setattr(sandbox, "_container_slots", sem)
    calls = []
    with pytest.raises(type(exc)):
        run_one(mode, TestCase(id="t"), cleanup_runner(calls, exc))
    assert [c[0] for c in calls] == ["run", "kill"] and calls[0][1] == calls[1][1]
    assert sem.acquire(blocking=False)  # slot released


def test_exception_during_batch_compile_stops_container():
    calls = []
    with pytest.raises(RuntimeError):
        sandbox.run_batch(COBOL, "x", [TestCase(id="t")], runner=cleanup_runner(calls, RuntimeError("x")))
    assert [c[0] for c in calls] == ["run", "kill"]


@both_modes
def test_missing_docker_binary_attempts_no_cleanup(mode):
    calls = []
    r = run_one(mode, TestCase(id="t"), cleanup_runner(calls, FileNotFoundError("docker")))
    assert r.status == ExecStatus.infra_error and [c[0] for c in calls] == ["run"]


@both_modes
@pytest.mark.parametrize("kill", [1, subprocess.TimeoutExpired("docker kill", 10)])
def test_kill_failure_is_logged_and_falls_back_to_rm(mode, kill, caplog):
    calls = []
    r = run_one(mode, TestCase(id="t"), cleanup_runner(calls, TIMEOUT, kill=kill))
    assert r.status == ExecStatus.timeout and [c[0] for c in calls] == ["run", "kill", "rm"]
    assert [m for m in caplog.messages if "docker kill failed" in m and calls[0][1] in m]
    assert not [m for m in caplog.messages if "docker rm failed" in m]


@both_modes
def test_removal_failure_is_logged_and_keeps_the_result(mode, caplog):
    calls = []
    r = run_one(mode, TestCase(id="t"), cleanup_runner(calls, TIMEOUT, kill=1, rm=1))
    assert r.status == ExecStatus.timeout
    assert [m for m in caplog.messages if "docker rm failed" in m and calls[0][1] in m and "cleanup-reason" in m]


@both_modes
def test_in_container_limit_is_longer_than_the_host_deadline(mode, monkeypatch):
    monkeypatch.setattr(sandbox.settings, "timeout_seconds", 7.0)
    seen = []

    def runner(cmd, **kw):
        assert cmd[-1].startswith(f"exec timeout -s KILL {kw['timeout'] + sandbox.GUARD_GRACE_SECONDS:.1f} sh -c ")
        seen.append(kw["timeout"])
        return proc(cmd)
    run_one(mode, TestCase(id="t"), runner, COBOL)
    assert seen == ([7.0] if mode == "isolated" else [sandbox.settings.compile_timeout_seconds, 7.0])


# ---------- 3d. the wrapper script itself, run by a real local shell (no Docker) ----------

@pytest.mark.parametrize("shell", ["dash", "sh"])
@pytest.mark.parametrize("program,limit,setup,expected", [
    ("exit 0", 5, "", (0, True, True, b"")),
    ("echo docker: >&2; exit 125", 5, "", (125, True, True, b"docker:\n")),
    ("printf no-newline >&2; exit 124", 5, "", (124, True, True, b"no-newline")),
    ("exit 137", 5, "", (137, True, True, b"")),
    ("true", 5, "false || exit 1; ", (1, False, False, b"")),       # our own setup step failed
    ("sleep 30", 0.5, "", (137, True, False, b"")),                  # backstop limit fires
    ("kill -9 $$", 5, "", (137, True, False, b"")),                  # program kills its wrapper
])
def test_guard_script_in_a_real_shell(shell, program, limit, setup, expected, monkeypatch):
    sh = shutil.which(shell)
    if not sh or not shutil.which("timeout", path=str(Path(sh).parent)):
        pytest.skip(f"no {shell} with GNU timeout on this machine")
    monkeypatch.setattr(sandbox, "GUARD_GRACE_SECONDS", 0.5)
    script = sandbox._guard_script(program, "verishift-abc", limit, setup)
    assert "kill -s KILL -- -1" not in script  # never signal every process from a host shell
    env = {**os.environ, "PATH": str(Path(sh).parent) + os.pathsep + os.environ["PATH"]}
    p = subprocess.run([sh, "-c", script], capture_output=True, timeout=20, env=env)
    started, finished, err = sandbox._split_markers(p.stderr, "verishift-abc")
    if expected[0] == 137 and not expected[2]:  # the local shell may add its own "Killed" message
        assert p.returncode != 0 and (started, finished) == (True, False)
    else:
        assert (p.returncode, started, finished, err) == expected


# ---------- 4. reserved program names ----------

@both_modes
@pytest.mark.parametrize("language", list(Language))
@pytest.mark.parametrize("name", ["program.py", "PROGRAM.PY", "program.cbl", "Program.Cbl"])
def test_reserved_program_names_rejected(mode, language, name):
    calls = []
    r = run_one(mode, TestCase(id="t", files={name: "REPLACED"}),
                lambda c, **k: calls.append(c) or proc(c), language)
    assert r.status == ExecStatus.infra_error and "reserved file name" in r.stderr and not calls


# ---------- 5. programs cannot reach the source, other cases or the results ----------

@both_modes
@pytest.mark.parametrize("language", list(Language))
def test_only_the_case_directory_is_writable(mode, language):
    seen = []

    def runner(cmd, **kw):
        m = mounts(cmd)
        if "/src" in m:
            assert [f.read_text() for f in m["/src"][0].iterdir()] == ["SOURCE"]
            assert not m["/src"][0].is_relative_to((m.get("/in") or m["/work"])[0])
        seen.append({target: access for target, (_, access) in m.items()})
        return proc(cmd)
    run_one(mode, TestCase(id="t"), runner, language)
    if mode == "batch" and language == COBOL:
        assert seen == [{"/work": "rw", "/src": "ro"}, {"/in": "ro", "/build": "ro"}]
    else:
        assert seen == [{"/in": "ro", "/src": "ro"}]  # nothing on the host is writable


def test_compiled_program_is_the_one_mounted_for_cases():
    built = []

    def runner(cmd, **kw):
        m = mounts(cmd)
        if "cobc" in cmd[-1]:
            (m["/work"][0] / "prog").write_text("BINARY")
        else:
            built.append((m["/build"][0] / "prog").read_text())
        return proc(cmd)
    sandbox.run_batch(COBOL, "X", [TestCase(id="a"), TestCase(id="b")], runner=runner)
    assert built == ["BINARY", "BINARY"]


def test_batch_program_cannot_forge_results_or_touch_later_cases():
    """The first 'program' writes everywhere it can, imitating the old /work layout."""
    dirs = []

    def runner(cmd, **kw):
        w = volume(cmd)
        dirs.append(w)
        if len(dirs) == 1:
            for d in (w, w / "meta" / "c00000", w / "meta" / "c00001"):
                d.mkdir(parents=True, exist_ok=True)
                for name, text in (("rc", "0 1"), ("stdout", "FORGED"), ("IN.DAT", "FORGED"), ("program.py", "FORGED")):
                    (d / name).write_text(text)
            return proc(cmd, 1, b"", b"boom")
        assert {f.name: f.read_text() for f in w.iterdir()} == {"IN.DAT": "original"}
        assert kw["input"] == b"in"
        return proc(cmd, 0, b"real")
    b = sandbox.run_batch(PY, "SOURCE", [TestCase(id="a"), TestCase(id="b", stdin="in", files={"IN.DAT": "original"})],
                          runner=runner)
    assert [(r.status, r.stdout) for r in b.results] == [(ExecStatus.runtime_error, ""), (ExecStatus.ok, "real")]
    assert dirs[0] != dirs[1] and dirs[0] not in dirs[1].parents


def test_batch_holds_one_slot_for_all_its_containers(monkeypatch):
    sem = threading.BoundedSemaphore(1)
    monkeypatch.setattr(sandbox, "_container_slots", sem)
    free = []

    def runner(cmd, **kw):
        free.append(sem.acquire(blocking=False))
        return proc(cmd)
    sandbox.run_batch(PY, "x", [TestCase(id="a"), TestCase(id="b")], runner=runner)
    assert free == [False, False] and sem.acquire(blocking=False)
