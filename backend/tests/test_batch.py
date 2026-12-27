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
    # identical except the mounts, container name and the in-container script
    strip = lambda c: [x for i, x in enumerate(c[:-1]) if x != "-v" and c[i - 1] not in ("-v", "--name", "--tmpfs")
                       and x != "--tmpfs"]
    assert len(fake.calls) == 4
    assert all(strip(iso) == strip(batch) for batch in fake.calls)
    # every case gets a size-limited /work and its inputs read-only; only the compile step writes to the host
    for case in fake.calls[1:]:
        assert any(x.startswith("/work:rw,size=") for x in case) and not any(x.endswith(":/work:rw") for x in case)


def test_compiles_once_then_one_container_per_case():
    fake = FakeBatchDocker()
    b = sandbox.run_batch(Language.cobol, "X", CASES, runner=fake)
    assert len(fake.calls) == 4
    assert ["cobc -x -free" in c[-1] for c in fake.calls] == [True, False, False, False]
    assert len({c[c.index("--name") + 1] for c in fake.calls}) == 4
    assert b.compile.status == "ok"
    assert [r.test_case_id for r in b.results] == ["TC0", "TC1", "TC2"]
    assert [r.stdout for r in b.results] == ["out0\n", "out1\n", "out2\n"]
    assert all(r.status == ExecStatus.ok and r.execution_mode == "mock" for r in b.results)
    assert b.execution_mode == "mock"


def test_stdin_and_files_laid_out_per_case():
    seen = []

    def runner(cmd, **kw):
        seen.append((kw["input"], {f.name: f.read_text() for f in volume(cmd).iterdir()}))
        return FakeBatchDocker()(cmd, **kw)
    cases = [TestCase(id="a"), TestCase(id="b", stdin="42\n", files={"IN.DAT": "rec"})]
    sandbox.run_batch(Language.python, "x", cases, runner=runner)
    assert seen == [(b"", {}), (b"42\n", {"IN.DAT": "rec"})]


def test_compile_error_fans_out():
    b = sandbox.run_batch(Language.cobol, "BAD", CASES,
                          runner=FakeBatchDocker(compile_rc=1, compile_err="syntax error"))
    assert b.compile.status == "compile_error" and "syntax" in b.compile.stderr
    assert all(r.status == ExecStatus.compile_error for r in b.results)


def test_compile_timeout():
    b = sandbox.run_batch(Language.cobol, "X", CASES, runner=FakeBatchDocker(compile_timeout=True))
    assert b.compile.status == "infra_error" and "program never started" in b.compile.stderr  # no program ran
    assert all(r.status == ExecStatus.infra_error for r in b.results)


def test_per_case_runtime_error_output_files_and_timeout():
    fake = FakeBatchDocker(cases={0: (3, "", "boom", {}), 1: (0, "ok\n", "", {"OUT.DAT": "rec\n"})},
                           timeout_after=2)
    cases = [CASES[0], TestCase(id="TC1", output_files=["OUT.DAT"]), CASES[2]]
    b = sandbox.run_batch(Language.cobol, "X", cases, runner=fake)
    assert [r.status for r in b.results] == [ExecStatus.runtime_error, ExecStatus.ok, ExecStatus.timeout]
    assert b.results[0].stderr == "boom" and b.results[0].exit_code == 3
    assert b.results[1].output_files == {"OUT.DAT": "rec\n"}


def test_truncation_flagged(monkeypatch):
    monkeypatch.setattr(settings, "max_output_bytes", 10)
    fake = FakeBatchDocker(cases={0: (0, "x" * 11, "", {})})
    b = sandbox.run_batch(Language.python, "x", CASES[:1], runner=fake)
    assert b.results[0].truncated and len(b.results[0].stdout) == 10


def test_case_timeout_kills_that_container_and_later_cases_still_run():
    fake = FakeBatchDocker(timeout_after=1)
    b = sandbox.run_batch(Language.cobol, "X", CASES, runner=fake)
    assert [c[1] for c in fake.calls] == ["run", "run", "run", "kill", "run", "kill"]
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
    assert "python -I -S /src/program.py" in fake.calls[0][-1]


def test_unsafe_file_name_rejected_before_docker():
    fake = FakeBatchDocker()
    b = sandbox.run_batch(Language.python, "x", [TestCase(id="a", files={"../x": ""})], runner=fake)
    assert not fake.calls and b.results[0].status == ExecStatus.infra_error
