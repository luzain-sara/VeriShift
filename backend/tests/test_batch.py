"""Batch execution tests — MOCKED Docker (tests/fakedocker.py). These verify the
host-side contract (command, file layout, result mapping), not real containers."""
from app.config import settings
from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase
from tests.fakedocker import FakeBatchDocker, volume

CASES = [TestCase(id=f"TC{i}", stdin=f"{i}\n") for i in range(3)]


def test_same_security_flags_as_isolated(tmp_path):
    iso = sandbox.build_docker_cmd(Language.cobol, tmp_path, "n")
    fake = FakeBatchDocker()
    sandbox.run_batch(Language.cobol, "X", CASES, runner=fake)
    batch = fake.calls[0]
    # identical except the volume path, container name and the in-container script
    strip = lambda c: [x for i, x in enumerate(c[:-1]) if c[i - 1] not in ("-v", "--name")]
    assert strip(iso) == strip(batch)


def test_compiles_once_single_container_for_all_cases():
    fake = FakeBatchDocker()
    b = sandbox.run_batch(Language.cobol, "X", CASES, runner=fake)
    assert len(fake.calls) == 1
    script = fake.calls[0][-1]
    assert script.count("cobc -x -free") == 1 and "for d in /work/cases/*/" in script
    assert b.compile.status == "ok" and b.compile.duration_ms == 120
    assert [r.test_case_id for r in b.results] == ["TC0", "TC1", "TC2"]
    assert [r.stdout for r in b.results] == ["out0\n", "out1\n", "out2\n"]
    assert all(r.status == ExecStatus.ok and r.execution_mode == "mock" for r in b.results)
    assert b.execution_mode == "mock"


def test_stdin_and_files_laid_out_per_case():
    seen = {}

    def runner(cmd, **kw):
        w = volume(cmd)
        seen["stdin"] = (w / "meta" / "c00001" / "stdin").read_text()
        seen["file"] = (w / "cases" / "c00001" / "IN.DAT").read_text()
        return FakeBatchDocker()(cmd, **kw)
    cases = [TestCase(id="a"), TestCase(id="b", stdin="42\n", files={"IN.DAT": "rec"})]
    sandbox.run_batch(Language.python, "x", cases, runner=runner)
    assert seen == {"stdin": "42\n", "file": "rec"}


def test_compile_error_fans_out():
    b = sandbox.run_batch(Language.cobol, "BAD", CASES,
                          runner=FakeBatchDocker(compile_rc=1, compile_err="syntax error"))
    assert b.compile.status == "compile_error" and "syntax" in b.compile.stderr
    assert all(r.status == ExecStatus.compile_error for r in b.results)


def test_compile_timeout():
    b = sandbox.run_batch(Language.cobol, "X", CASES, runner=FakeBatchDocker(compile_rc=124))
    assert b.compile.status == "timeout"
    assert all(r.status == ExecStatus.timeout for r in b.results)


def test_per_case_timeout_runtime_error_and_output_files():
    fake = FakeBatchDocker(cases={0: (124, "", "", {}), 1: (3, "", "boom", {}),
                                  2: (0, "ok\n", "", {"OUT.DAT": "rec\n"})})
    cases = CASES[:2] + [TestCase(id="TC2", output_files=["OUT.DAT"])]
    b = sandbox.run_batch(Language.cobol, "X", cases, runner=fake)
    assert [r.status for r in b.results] == [ExecStatus.timeout, ExecStatus.runtime_error, ExecStatus.ok]
    assert b.results[1].stderr == "boom" and b.results[1].exit_code == 3
    assert b.results[2].output_files == {"OUT.DAT": "rec\n"}


def test_truncation_flagged(monkeypatch):
    monkeypatch.setattr(settings, "max_output_bytes", 10)
    fake = FakeBatchDocker(cases={0: (0, "x" * 11, "", {})})
    b = sandbox.run_batch(Language.python, "x", CASES[:1], runner=fake)
    assert b.results[0].truncated and len(b.results[0].stdout) == 10


def test_overall_timeout_kills_container_and_marks_unfinished():
    fake = FakeBatchDocker(timeout_after=1)
    b = sandbox.run_batch(Language.cobol, "X", CASES, runner=fake)
    assert fake.calls[-1][1] == "kill"
    assert b.results[0].status == ExecStatus.ok
    assert [r.status for r in b.results[1:]] == [ExecStatus.timeout, ExecStatus.timeout]


def test_docker_infra_error():
    b = sandbox.run_batch(Language.python, "x", CASES,
                          runner=FakeBatchDocker(docker_rc=125, docker_err=b"Unable to find image"))
    assert b.compile.status == "infra_error"
    assert all(r.status == ExecStatus.infra_error for r in b.results)


def test_python_batch_has_no_compile_step():
    fake = FakeBatchDocker()
    b = sandbox.run_batch(Language.python, "x", CASES, runner=fake)
    assert b.compile.status == "not_applicable" and "cobc" not in fake.calls[0][-1]
    assert "python -I -S /work/program.py" in fake.calls[0][-1]


def test_unsafe_file_name_rejected_before_docker():
    fake = FakeBatchDocker()
    b = sandbox.run_batch(Language.python, "x", [TestCase(id="a", files={"../x": ""})], runner=fake)
    assert not fake.calls and b.results[0].status == ExecStatus.infra_error
