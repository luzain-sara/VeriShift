"""Workspace limits, bounded capture and the single retry. Docker is MOCKED, except that the bounded
reader is run against a real local process; test_docker_integration.py covers the containers."""
import subprocess
import sys

import pytest

from app.config import settings
from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase
from tests.fakedocker import mounts, not_started, overran, ran

PY = Language.python
CASE = TestCase(id="t", output_files=["OUT"])
TRANSIENT = b"docker: Error response from daemon: failed to create shim task: unexpected EOF"


def script_of(code):
    return [sys.executable, "-c", code]


def test_a_flood_is_read_but_not_kept_and_the_end_survives():
    code = "import sys; w=sys.stdout.buffer.write; w(b'a'*30_000_000); w(b'END')"
    done = sandbox._bounded_run(script_of(code), b"", 60)
    limit = 2 * settings.max_output_bytes + settings.max_output_files_total_bytes * 4 // 3 + 65536
    assert done.returncode == 0 and done.stdout.endswith(b"END")
    assert len(done.stdout) <= limit + sandbox._Capture.TAIL


def test_bounded_run_passes_input_and_times_out_like_subprocess_run():
    echo = sandbox._bounded_run(script_of("import sys; sys.stdout.write(sys.stdin.read())"), b"hello", 60)
    assert echo.stdout == b"hello"
    sleeper = "import sys, time; sys.stderr.write('partial'); sys.stderr.flush(); time.sleep(60)"
    with pytest.raises(subprocess.TimeoutExpired) as e:
        sandbox._bounded_run(script_of(sleeper), b"", 3)
    assert e.value.stderr == b"partial"


def test_the_case_work_folder_is_size_limited_and_nothing_on_the_host_is_writable():
    seen = []
    sandbox.run_case(PY, "x", CASE, runner=lambda c, **k: seen.append(c) or ran(c))
    work = seen[0][seen[0].index("--tmpfs", seen[0].index("--tmpfs") + 1) + 1]
    assert work == f"/work:rw,size={settings.work_dir_bytes},nr_inodes={settings.work_dir_inodes},mode=1777"
    assert {access for _, access in mounts(seen[0]).values()} == {"ro"}


def test_inputs_larger_than_the_work_folder_are_refused(monkeypatch):
    monkeypatch.setattr(settings, "work_dir_bytes", 10)
    case = TestCase(id="t", files={"in": "x" * 11})
    for result in (sandbox.run_case(PY, "x", case, runner=lambda c, **k: ran(c)),
                   sandbox.run_batch(PY, "x", [case], runner=lambda c, **k: ran(c)).results[0]):
        assert result.status == ExecStatus.infra_error and "work folder" in result.stderr


def reply(block):
    """A finished run whose wrapper sent exactly `block` for its outputs."""
    def runner(cmd, **kw):
        name = cmd[cmd.index("--name") + 1]
        err = f"{name}:started\n{name}:program\n{block.replace('M', name)}oops\n{name}:finished\n"
        return subprocess.CompletedProcess(cmd, 0, b"", err.encode())
    return runner


@pytest.mark.parametrize("block", ["", "M:outputs ok\n", "M:outputs ok\nM:file 0 ok eA==\n",
                                   "M:outputs ok\nM:file 7 ok eA==\nM:end\n"],
                         ids=["absent", "cut-after-header", "no-end", "unknown-file"])
def test_outputs_that_did_not_arrive_whole_are_not_read_as_unwritten(block):
    result = sandbox.run_case(PY, "x", CASE, runner=reply(block))
    assert result.status == ExecStatus.infra_error and "could not be collected" in result.stderr


def test_a_full_work_folder_marks_the_result_truncated_and_the_block_never_reaches_stderr():
    result = sandbox.run_case(PY, "x", CASE, runner=reply("M:outputs full\nM:file 0 ok eA==\nM:end\n"))
    assert result.truncated and result.output_files == {"OUT": "x"} and result.stderr == "oops\n"


# ---------- one retry, only for a failure that provably ran nothing ----------

class Daemon:
    """`failures` are returned by the first `docker run`s; later ones succeed."""

    def __init__(self, *failures, listed=b"", ps_rc=0):
        self.failures, self.listed, self.ps_rc, self.names = list(failures), listed, ps_rc, []

    def __call__(self, cmd, **kw):
        if cmd[1] == "ps":
            return subprocess.CompletedProcess(cmd, self.ps_rc, self.listed, b"")
        if cmd[1] != "run":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        self.names.append(cmd[cmd.index("--name") + 1])
        if not self.failures:
            return ran(cmd, out=b"done\n")
        failure = self.failures.pop(0)
        if failure == "overrun":
            raise overran(cmd)
        return not_started(cmd, *failure)


def isolated(runner):
    return sandbox.run_case(PY, "x", TestCase(id="t"), runner=runner)


def batched(runner):
    return sandbox.run_batch(PY, "x", [TestCase(id="t")], runner=runner).results[0]


@pytest.mark.parametrize("run", [isolated, batched])
def test_a_transient_failure_is_retried_once_in_a_new_container(run, caplog):
    daemon = Daemon((125, TRANSIENT))
    result = run(daemon)
    assert result.status == ExecStatus.ok and result.stdout == "done\n"
    assert result.stderr == ""  # stderr is compared, so a successful result carries no note
    assert len(set(daemon.names)) == 2 and "retrying once" in caplog.text


@pytest.mark.parametrize("run", [isolated, batched])
def test_a_second_failure_is_reported_with_both_attempts_and_not_retried_again(run):
    daemon = Daemon((125, TRANSIENT), (125, TRANSIENT), (125, TRANSIENT))
    result = run(daemon)
    assert result.status == ExecStatus.infra_error and len(daemon.names) == 2
    assert "attempt 1 of 2" in result.stderr and result.stderr.count("unexpected EOF") == 2


@pytest.mark.parametrize("daemon", [
    Daemon((125, b"docker: Error response from daemon: No such image: x")),
    Daemon((125, b"failed to create shim task: error mounting /x: unexpected EOF")),
    Daemon((125, b"docker: Error response from daemon: something else")),
    Daemon((125, b"error during connect: unexpected EOF")),
    Daemon((1, TRANSIENT)),
    Daemon((125, TRANSIENT), listed=b"abc123\n"),
    Daemon((125, TRANSIENT), ps_rc=1),
    Daemon("overrun"),
], ids=["missing-image", "bad-mount", "unknown-error", "dropped-connection", "other-exit-code",
        "container-still-there",
        "removal-unconfirmed", "timeout"])
def test_nothing_else_is_retried(daemon):
    assert isolated(daemon).status != ExecStatus.ok and len(daemon.names) == 1


def test_a_retry_that_overruns_is_not_blamed_on_the_program():
    result = isolated(Daemon((125, TRANSIENT), "overrun"))
    assert result.status == ExecStatus.infra_error and "attempt 1 of 2" in result.stderr


@pytest.mark.parametrize("returncode", [1, 137])
def test_a_program_failure_is_not_retried(returncode):
    runs = []

    def runner(cmd, **kw):
        runs.append(cmd)
        return ran(cmd, returncode)
    assert isolated(runner).status == ExecStatus.runtime_error and len(runs) == 1


def test_a_compiled_program_that_cannot_be_saved_is_not_a_compile_error():
    result = sandbox.run_batch(Language.cobol, "x", [TestCase(id="t")], runner=lambda c, **k: ran(c, 96))
    assert result.compile.status == "infra_error" and "could not be saved" in result.compile.stderr


@pytest.mark.parametrize("returncode, status", [(137, ExecStatus.runtime_error), (0, ExecStatus.infra_error)])
def test_a_program_that_kills_its_wrapper_is_its_own_failure(returncode, status):
    def runner(cmd, **kw):
        if cmd[1] != "run":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")  # Docker answers
        return ran(cmd, returncode, finished=False)
    assert sandbox.run_case(PY, "x", CASE, runner=runner).status == status


def test_outputs_differing_only_in_case_stay_separate():
    case = TestCase(id="t", output_files=["OUT", "out"])
    block = "M:outputs ok\nM:file 0 ok eA==\nM:file 1 missing \nM:end\n"
    assert sandbox.run_case(PY, "x", case, runner=reply(block)).output_files == {"OUT": "x"}
