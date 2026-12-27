"""A result may only say a program ran when the sandbox confirmed that it started.

The first group needs no Docker: it keeps the REAL subprocess.run and host clock, and replaces only the
docker command with a local process that behaves like a hung or a slow client. The last group needs
real Docker."""
import re
import shlex
import shutil
import subprocess
import sys

import pytest

from app.config import settings
from app.executor import sandbox
from app.pipeline.contracts import ComparisonPolicy
from app.pipeline.review import observed_execution
from app.pipeline.verification import report_from_results
from app.schemas import ExecResult, ExecStatus, Language, TestCase
from tests.fakedocker import markers, not_started, ran
from tests.test_pipeline_runtime import api, create, gemini, store, wait  # noqa: F401 - fixtures
from tests.conftest import approval
CASE = TestCase(id="c", stdin="")
BOTH = [Language.cobol, Language.python]


@pytest.fixture
def client(monkeypatch):
    """`client(*markers, stderr="")`: every `docker run` becomes a process that prints those markers and
    then sleeps. With no markers it is a daemon that never answers."""
    def use(*markers, stderr=""):
        def command(language, workdir, name):
            text = "".join(f"{name}:{m}\n" for m in markers) + stderr
            code = (f"import sys, time; sys.stderr.buffer.write({text.encode()!r}); sys.stderr.flush(); "
                    "time.sleep(60)")
            return [sys.executable, "-c", code, "image", "sh", "-c", "script"]
        monkeypatch.setattr(sandbox, "build_docker_cmd", command)
        monkeypatch.setattr(sandbox, "resolve_image", lambda language, runner=None: sandbox.Image())
        monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
        monkeypatch.setattr(settings, "docker_bin", "no-such-docker")  # for the kill after a timeout
    return use


def report(cobol, python):
    return report_from_results("source", "candidate", [CASE], cobol_results=[cobol], python_results=[python],
                               policy=ComparisonPolicy())


def nothing_ran(*results):
    observed = observed_execution(report(results[0], results[-1]))
    assert observed["coverage"] == "none" and observed["cases_executed"] == 0
    assert report(results[0], results[-1]).errored == 1  # never a match, so never approvable


# ---------- the real host clock ----------

@pytest.mark.parametrize("language", BOTH)
def test_a_daemon_that_never_answers_is_not_a_program_timeout(client, language):
    client()
    result = sandbox.run_case(language, "source", CASE, timeout=2)
    assert result.status == ExecStatus.infra_error and result.execution_mode == "docker"
    assert "start not confirmed" in result.stderr and result.exit_code is None
    nothing_ran(result)


def test_what_the_client_said_before_it_hung_is_kept(client):
    client(stderr="error during connect: synthetic pipe is busy\n")
    result = sandbox.run_case(Language.python, "source", CASE, timeout=2)
    assert result.status == ExecStatus.infra_error and "synthetic pipe is busy" in result.stderr


@pytest.mark.parametrize("language", BOTH)
def test_a_sandbox_that_started_without_the_program_is_not_a_program_timeout(client, language):
    """For COBOL the time ran out while compiling."""
    client("started")
    result = sandbox.run_case(language, "source", CASE, timeout=2)
    assert result.status == ExecStatus.infra_error and "program never started" in result.stderr
    nothing_ran(result)


@pytest.mark.parametrize("language", BOTH)
def test_a_program_that_started_and_overran_is_a_timeout(client, language):
    """The markers survive the host killing the client, which is platform-specific behaviour."""
    client("started", "program")
    result = sandbox.run_case(language, "source", CASE, timeout=3)
    assert result.status == ExecStatus.timeout and result.stderr == ""
    assert observed_execution(report(result, result))["coverage"] == "complete"


def test_batch_compile_against_a_hung_daemon(client):
    client()
    batch = sandbox.run_batch(Language.cobol, "source", [CASE], compile_timeout=2)
    assert batch.compile.status == "infra_error" and "start not confirmed" in batch.compile.stderr
    assert [r.status for r in batch.results] == [ExecStatus.infra_error]


def test_a_compile_that_started_and_overran_is_not_execution(client):
    client("started", stderr="cobc: synthetic diagnostic\n")
    batch = sandbox.run_batch(Language.cobol, "source", [CASE], compile_timeout=2)
    assert batch.compile.status == "infra_error" and [r.status for r in batch.results] == [ExecStatus.infra_error]
    assert "compilation exceeded" in batch.compile.stderr and "synthetic diagnostic" in batch.compile.stderr
    nothing_ran(batch.results[0])


@pytest.mark.parametrize("markers, status", [((), ExecStatus.infra_error),
                                             (("started",), ExecStatus.infra_error),
                                             (("started", "program"), ExecStatus.timeout)])
def test_batch_cases(client, markers, status):
    client(*markers)
    batch = sandbox.run_batch(Language.python, "source", [CASE], case_timeout=3)
    assert [r.status for r in batch.results] == [status]


def test_a_hung_daemon_does_not_make_a_batch_wait_for_every_case(client):
    client()
    cases = [TestCase(id=f"c{n}") for n in range(20)]
    batch = sandbox.run_batch(Language.python, "source", cases, case_timeout=2)
    assert {r.status for r in batch.results} == {ExecStatus.infra_error} and len(batch.results) == 20
    assert sum(r.duration_ms for r in batch.results) < 10_000  # the other 19 were not attempted


@pytest.mark.parametrize("language", BOTH)
def test_docker_unavailable(monkeypatch, language):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
    monkeypatch.setattr(settings, "docker_bin", "no-such-docker")
    result = sandbox.run_case(language, "source", CASE)
    assert result.status == ExecStatus.infra_error and "docker not available" in result.stderr
    nothing_ran(result)


# ---------- what a completed `docker run` can claim (scripted client) ----------

@pytest.mark.parametrize("language, rc, program, status", [
    (Language.python, 0, True, ExecStatus.ok),
    (Language.python, 1, True, ExecStatus.runtime_error),
    (Language.python, 137, False, ExecStatus.infra_error),
    (Language.cobol, sandbox.COMPILE_FAIL_EXIT, False, ExecStatus.compile_error),
    (Language.cobol, sandbox.COMPILE_FAIL_EXIT, True, ExecStatus.runtime_error),  # the program's own exit code
    (Language.cobol, 137, False, ExecStatus.infra_error),  # the compiler was killed
])
def test_completed_containers(language, rc, program, status):
    def runner(cmd, **kw):
        if cmd[1] == "run":
            return ran(cmd, rc, out=b"out\n", err=b"note\n", program=program)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    result = sandbox.run_case(language, "source", CASE, runner=runner)
    assert result.status == status, result.stderr
    assert ":program" not in result.stderr and ":started" not in result.stderr
    if status == ExecStatus.infra_error:
        assert "program never started" in result.stderr and "note" in result.stderr


def test_a_failed_docker_run_is_unchanged():
    def runner(cmd, **kw):
        if cmd[1] == "run":
            return not_started(cmd, 125, b"docker: Error response from daemon: synthetic")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    result = sandbox.run_case(Language.python, "source", CASE, runner=runner)
    assert result.status == ExecStatus.infra_error and "synthetic" in result.stderr


# ---------- what the launch marker does and does not show ----------

@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh")
@pytest.mark.parametrize("present", [True, False])
def test_no_launch_marker_without_something_to_launch(tmp_path, present, monkeypatch):
    """The real script, run by the local shell with its folders redirected. Not Docker."""
    folder = tmp_path / "with a space"  # as in many Windows user folders
    folder.mkdir()
    if present:
        (folder / "program.py").write_text("print('HI')", encoding="utf-8")
    # Redirect before _guard_script quotes the whole script, in one pass so that an inserted
    # path is never rewritten again.
    # A host shell never gets the output collection, which kills processes and reads /work.
    monkeypatch.setattr(sandbox, "_collect_script", lambda outputs: "")
    built = sandbox.build_isolated_script(Language.python)
    assert "kill " not in built
    inner = re.sub(r"/(?:work|src|tmp)\b", lambda _: shlex.quote(folder.as_posix()), built)
    script = sandbox._guard_script(inner, "probe", 30).removeprefix("exec ")
    done = subprocess.run([shutil.which("sh"), "-c", script], capture_output=True, timeout=60)
    assert b"probe:started" in done.stderr, done.stderr
    assert (b"probe:program" in done.stderr) is present, done.stderr


def python_result(stderr, stdout=""):
    return ExecResult(test_case_id="c", status=ExecStatus.runtime_error, exit_code=1, stdout=stdout,
                      stderr=stderr, execution_mode="docker")


_PARSE_FAILURE = '  File "/src/program.py", line 1\n    def broken(:\n               ^\nSyntaxError: invalid syntax\n'
_RAISED = 'Traceback (most recent call last):\n  File "/src/program.py", line 1, in <module>\nSyntaxError: x\n'


@pytest.mark.parametrize("stderr, executed", [(_PARSE_FAILURE, 0), (_RAISED, 1)], ids=["does-not-parse", "raised"])
def test_a_file_that_does_not_parse_is_not_counted_as_executed(stderr, executed):
    cobol = ExecResult(test_case_id="c", status=ExecStatus.ok, exit_code=0, execution_mode="docker")
    checked = report(cobol, python_result(stderr))
    observed = observed_execution(checked)
    assert (observed["cases_executed"], observed["coverage"]) == (executed, "complete" if executed else "partial")
    assert checked.matched == 0


@pytest.mark.parametrize("before_launch", [False, True], ids=["hung-daemon", "compile-overran"])
def test_unconfirmed_execution_cannot_be_approved(api, monkeypatch, before_launch, docker_mode):
    def runner(cmd, **kw):
        if cmd[1] != "run":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        raise subprocess.TimeoutExpired(cmd, 1, stderr=markers(cmd, False) if before_launch else b"")

    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", runner)
    run = wait(api, create(api, python_source="print('same')\n")["id"])
    assert run["status"] == "failed"
    execution = api.get(f"/api/runs/{run['id']}/evidence").json()["execution"]
    assert (execution["status"], execution["coverage"], execution["cases_executed"]) == ("not_run", "none", 0)
    assert api.get(f"/api/runs/{run['id']}/export").json()["provenance"]["execution"] == execution
    review = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert review.status_code == 409


# ---------- real Docker: needs `sh sandbox/build.sh` ----------

_HEADER = "       IDENTIFICATION DIVISION.\n       PROGRAM-ID. T.\n"
_LOOP = _HEADER + ("       DATA DIVISION.\n       WORKING-STORAGE SECTION.\n       01 WS-N PIC 9 VALUE 0.\n"
                   "       PROCEDURE DIVISION.\n       MAIN-PARA.\n           PERFORM UNTIL WS-N = 1\n"
                   "               CONTINUE\n           END-PERFORM.\n           STOP RUN.\n")
_HELLO = _HEADER + "       PROCEDURE DIVISION.\n       MAIN-PARA.\n           DISPLAY \"HI\".\n           STOP RUN.\n"
_EXIT_97 = _HEADER + ("       PROCEDURE DIVISION.\n       MAIN-PARA.\n           MOVE 97 TO RETURN-CODE.\n"
                      "           STOP RUN.\n")


@pytest.fixture
def docker():
    available, why = sandbox.docker_available()
    if not available:
        pytest.skip(f"Docker unavailable: {why}")


@pytest.mark.parametrize("language, source, status, out", [
    (Language.cobol, _HELLO, ExecStatus.ok, "HI\n"),
    (Language.python, "print('HI')", ExecStatus.ok, "HI\n"),
    (Language.cobol, _LOOP, ExecStatus.timeout, ""),
    (Language.python, "while True:\n    pass\n", ExecStatus.timeout, ""),
    (Language.cobol, _EXIT_97, ExecStatus.runtime_error, ""),
    (Language.cobol, _HEADER + "       PROCEDURE DIVISION.\n           MOVE 1 TO UNDECLARED.\n",
     ExecStatus.compile_error, ""),
], ids=["cobol-ok", "python-ok", "cobol-overruns", "python-overruns", "cobol-exit-97", "cobol-compile-error"])
def test_real_statuses(docker, language, source, status, out):
    result = sandbox.run_case(language, source, CASE, timeout=20 if status != ExecStatus.timeout else 8)
    assert (result.status, result.stdout) == (status, out), result.stderr
    assert ":program" not in result.stderr and ":started" not in result.stderr
    if status == ExecStatus.ok:
        assert result.stderr == ""


@pytest.mark.parametrize("language, source", [(Language.cobol, _LOOP), (Language.python, "while True:\n    pass\n")])
def test_real_batch_overrun(docker, language, source):
    batch = sandbox.run_batch(language, source, [CASE], case_timeout=8)
    assert [r.status for r in batch.results] == [ExecStatus.timeout], batch.results[0].stderr
    assert batch.results[0].stderr == ""


def test_real_limit_that_ends_before_the_launch(docker):
    """Ten milliseconds is not enough to start a container. (A fast runner can start and compile in 0.2 s.)"""
    result = sandbox.run_case(Language.cobol, _LOOP, CASE, timeout=0.01)
    assert result.status == ExecStatus.infra_error and "[verishift]" in result.stderr, result.stderr
    batch = sandbox.run_batch(Language.cobol, _LOOP, [CASE], compile_timeout=0.01)
    assert batch.compile.status == "infra_error" and "[verishift]" in batch.compile.stderr, batch.compile.stderr
    assert [r.status for r in batch.results] == [ExecStatus.infra_error]


@pytest.mark.parametrize("source, executed", [("def broken(:\n", 0), ("print(", 0), ("compile('(', 'x', 'exec')", 1)],
                         ids=["does-not-parse", "unclosed", "raised-while-running"])
def test_real_python_parse_failure(docker, source, executed):
    result = sandbox.run_case(Language.python, source, CASE, timeout=20)
    assert result.status == ExecStatus.runtime_error
    assert observed_execution(report(result, result))["cases_executed"] == (1 if executed else 0), result.stderr
