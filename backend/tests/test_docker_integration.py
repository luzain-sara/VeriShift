"""REAL end-to-end sandbox tests. Skipped unless Docker is reachable.
Prereq: sh sandbox/build.sh"""
import os
import subprocess
from pathlib import Path
import pytest
from app.executor import sandbox
from app.pipeline.verification import missing_outputs, report_from_results
from app.reports import ComparisonPolicy
from tests.test_pipeline_runtime import api, create, gemini, wait  # noqa: F401
from app.schemas import ExecStatus, Language, TestCase
from tests.conftest import approval

ok, why = sandbox.docker_available()
pytestmark = pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}")
SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def test_cobol_hello():
    r = sandbox.run_case(Language.cobol, (SAMPLES / "hello.cbl").read_text(),
                         TestCase(id="c", stdin="WORLD\n"), timeout=60)
    assert r.status == ExecStatus.ok, r.stderr
    assert r.stdout.strip() == "HELLO WORLD"


def test_python_hello():
    r = sandbox.run_case(Language.python, (SAMPLES / "hello.py").read_text(),
                         TestCase(id="p", stdin="WORLD\n"))
    assert r.status == ExecStatus.ok, r.stderr
    assert r.stdout.strip() == "HELLO WORLD"


def test_python_no_network():
    src = "import socket\nsocket.create_connection(('1.1.1.1', 53), timeout=2)"
    assert sandbox.run_case(Language.python, src, TestCase(id="n")).status == ExecStatus.runtime_error


def test_python_timeout():
    r = sandbox.run_case(Language.python, "while True: pass", TestCase(id="t"), timeout=2)
    assert r.status == ExecStatus.timeout


# ---- hardening checks (REAL Docker only) ----

def test_stdout_flood_is_bounded_and_flagged():
    src = "import sys\nwhile True: sys.stdout.write('x' * 65536)"
    r = sandbox.run_case(Language.python, src, TestCase(id="flood"), timeout=5)
    assert r.truncated and len(r.stdout) <= sandbox.settings.max_output_bytes


def test_output_file_written_and_bounded():
    src = "open('OUT.DAT','w').write('y' * 3_000_000)"
    r = sandbox.run_case(Language.python, src, TestCase(id="f", output_files=["OUT.DAT"]))
    assert r.status == ExecStatus.ok and r.truncated
    assert len(r.output_files["OUT.DAT"]) <= sandbox.settings.max_output_bytes


def test_batch_cobol_compiles_once_and_runs_cases():
    b = sandbox.run_batch(Language.cobol, (SAMPLES / "hello.cbl").read_text(),
                          [TestCase(id="a", stdin="A\n"), TestCase(id="b", stdin="B\n")])
    assert b.compile.status == "ok", b.compile.stderr
    assert [r.stdout.strip() for r in b.results] == ["HELLO A", "HELLO B"]


def test_batch_case_timeout():
    b = sandbox.run_batch(Language.python, "while True: pass", [TestCase(id="t")], case_timeout=2)
    assert b.results[0].status == ExecStatus.timeout


def test_root_filesystem_is_read_only_and_user_is_not_root():
    src = "import os\ntry:\n open('/etc/x','w')\n print('WRITABLE')\nexcept OSError:\n print('RO')\nprint(os.getuid())"
    r = sandbox.run_case(Language.python, src, TestCase(id="ro"))
    assert r.stdout.split() == ["RO", "10001"]


def _leftovers():
    import tempfile
    return {p.name for p in Path(tempfile.gettempdir()).glob("verishift-*")}


def test_program_can_update_and_append_to_an_input_file():
    src = ("open('in.txt','a').write('appended\\n')\n"
           "open('data.txt','r+').write('Z')\n")
    case = TestCase(id="u", files={"in.txt": "first\n", "data.txt": "abc"}, output_files=["in.txt", "data.txt"])
    r = sandbox.run_case(Language.python, src, case)
    assert r.status == ExecStatus.ok, r.stderr
    assert r.output_files == {"in.txt": "first\nappended\n", "data.txt": "Zbc"}


def test_subfolders_the_program_creates_are_cleaned_up():
    before = _leftovers()
    src = ("import os\n"
           "os.makedirs('sub/deep')\n"
           "open('sub/deep/f.txt','w').write('x')\n"
           "os.mkdir('locked', 0o700)\n"
           "open('locked/g.txt','w').write('y')\n"
           "os.chmod('locked', 0o500)\n"
           "print('made')\n")
    r = sandbox.run_case(Language.python, src, TestCase(id="d"))
    assert r.status == ExecStatus.ok and r.stdout.strip() == "made", r.stderr
    assert _leftovers() - before == set()


def test_src_stays_read_only():
    src = ("import os\n"
           "try:\n    open('/src/x','w')\n    print('WROTE')\nexcept OSError:\n    print('ro')\n")
    r = sandbox.run_case(Language.python, src, TestCase(id="s"))
    assert r.status == ExecStatus.ok and r.stdout.strip() == "ro", r.stderr


def test_unreadable_declared_output_is_reported_not_dropped():
    src = "import os\nopen('OUT','w').write('x')\nos.chmod('OUT', 0)\n"
    before = _leftovers()
    r = sandbox.run_case(Language.python, src, TestCase(id="o", output_files=["OUT"]))
    # /work is inside the container on every host, so the permission is real on Windows too
    assert r.status == ExecStatus.infra_error, (r.status, r.stderr)
    assert "declared output file 'OUT' exists but could not be read" in r.stderr
    assert _leftovers() - before == set()


# ---- required output files, compared between real COBOL and real Python ----

_FILE_COBOL = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. T.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT OUT-FILE ASSIGN TO "OUT.DAT"
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD OUT-FILE.
       01 OUT-REC PIC X(5).
       PROCEDURE DIVISION.
       MAIN-PARA.
{body}           STOP RUN.
"""
_OPEN_CLOSE = "           OPEN OUTPUT OUT-FILE.\n{}           CLOSE OUT-FILE.\n"
_COBOL_WRITES = {
    "text": _OPEN_CLOSE.format("           MOVE \"HELLO\" TO OUT-REC.\n           WRITE OUT-REC.\n"),
    "empty": _OPEN_CLOSE.format(""),
    "nothing": "",
}
_PYTHON_WRITES = {
    "text": "open('OUT.DAT', 'w').write('HELLO\\n')\n",
    "other": "open('OUT.DAT', 'w').write('WORLD\\n')\n",
    "empty": "open('OUT.DAT', 'w').close()\n",
    "nothing": "pass\n",
}


@pytest.mark.parametrize("cobol, python, verdict, unwritten_by", [
    ("text", "text", "match", None),
    ("text", "other", "mismatch", None),
    ("empty", "empty", "match", None),
    ("empty", "nothing", "mismatch", "Python"),
    ("nothing", "text", "mismatch", "COBOL"),
    ("text", "nothing", "mismatch", "Python"),
    ("nothing", "nothing", "cobol_error", "COBOL and Python"),
])
def test_required_output_file(cobol, python, verdict, unwritten_by):
    case = TestCase(id="o", output_files=["OUT.DAT"])
    original = sandbox.run_case(Language.cobol, _FILE_COBOL.format(body=_COBOL_WRITES[cobol]), case, timeout=60)
    modern = sandbox.run_case(Language.python, _PYTHON_WRITES[python], case)
    assert original.status == ExecStatus.ok, original.stderr
    assert modern.status == ExecStatus.ok, modern.stderr
    compared = report_from_results("cobol", "python", [case], cobol_results=[original],
                                   python_results=[modern], policy=ComparisonPolicy()).cases[0]
    assert compared.verdict == verdict, compared.diffs
    expected = [("OUT.DAT", unwritten_by)] if unwritten_by else []
    assert missing_outputs(case.output_files, original, modern) == expected


# ---- output that is not text, compared by its bytes ----

_BYTE_COBOL = _FILE_COBOL.replace("LINE SEQUENTIAL", "SEQUENTIAL").replace("PIC X(5)", "PIC X(1)").format(
    body=_OPEN_CLOSE.format("           MOVE X\"FF\" TO OUT-REC.\n           WRITE OUT-REC.\n")
    + "           DISPLAY OUT-REC WITH NO ADVANCING.\n"
      "           DISPLAY OUT-REC UPON SYSERR WITH NO ADVANCING.\n")


def _byte_python(out=b"\xff", err=b"\xff", file=b"\xff"):
    return (f"import sys\nopen('OUT.DAT','wb').write({file!r})\n"
            f"sys.stdout.buffer.write({out!r})\nsys.stderr.buffer.write({err!r})\n")


@pytest.mark.parametrize("batch", [False, True], ids=["isolated", "batch"])
@pytest.mark.parametrize("python, differing", [
    (_byte_python(), []),
    (_byte_python(out=b"\xfe"), ["stdout"]),
    (_byte_python(err=b"\xfe"), ["stderr"]),
    (_byte_python(file=b"\xfe"), ["file:OUT.DAT"]),
    (_byte_python(out="\ufffd".encode()), ["stdout"]),
], ids=["identical", "stdout", "stderr", "file", "replacement-character"])
def test_bytes_that_are_not_text(batch, python, differing):
    case = TestCase(id="b", output_files=["OUT.DAT"])

    def execute(language, source):
        if batch:
            return sandbox.run_batch(language, source, [case]).results[0]
        return sandbox.run_case(language, source, case, timeout=60)

    original, modern = execute(Language.cobol, _BYTE_COBOL), execute(Language.python, python)
    assert original.status == ExecStatus.ok, original.stderr
    assert modern.status == ExecStatus.ok, modern.stderr
    assert sorted(original.undecoded_sha256) == ["file:OUT.DAT", "stderr", "stdout"]
    compared = report_from_results("cobol", "python", [case], cobol_results=[original],
                                   python_results=[modern], policy=ComparisonPolicy()).cases[0]
    assert [d.channel for d in compared.diffs] == differing
    assert compared.verdict == ("mismatch" if differing else "match")


# ---- approval of evidence produced by the real sandbox, through the API ----

def test_real_evidence_can_be_approved(api, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)  # the gemini fixture fakes it
    cobol = ('       IDENTIFICATION DIVISION.\n       PROGRAM-ID. T.\n       PROCEDURE DIVISION.\n'
             '       MAIN-PARA.\n           DISPLAY "HI".\n           STOP RUN.\n')
    run = wait(api, create(api, cobol_source=cobol, python_source="print('HI')\n",
                           test_cases=[{"id": "r1", "stdin": ""}])["id"])
    assert run["status"] == "completed", run["progress"]
    assert run["evidence"]["execution_mode"] == "docker"
    response = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert response.status_code == 201, response.json()
    assert api.get(f"/api/runs/{run['id']}/export").json()["latest_human_decision"] == "approve"


# ---- resource limits and workspace (REAL Docker only) ----

def test_work_folder_is_limited_and_a_full_one_is_flagged(monkeypatch):
    monkeypatch.setattr(sandbox.settings, "work_dir_bytes", 1024 * 1024)
    src = "f = open('big', 'wb', 0)\ntry:\n    while True: f.write(b'x' * 65536)\nexcept OSError:\n    print('full')"
    r = sandbox.run_case(Language.python, src, TestCase(id="disk"))
    assert r.status == ExecStatus.ok and r.stdout == "full\n" and r.truncated


@pytest.mark.parametrize("language", list(Language))
def test_inputs_are_writable_copies_and_outputs_come_back(language):
    source = {Language.python: "open('OUT','w').write(open('in').read()); open('in','a').write('b')",
              Language.cobol: (SAMPLES / "hello.cbl").read_text()}[language]
    wanted = ["in", "OUT"]
    case = TestCase(id="io", stdin="A\n", files={"in": "a"}, output_files=wanted)
    for r in (sandbox.run_case(language, source, case), sandbox.run_batch(language, source, [case]).results[0]):
        assert r.status == ExecStatus.ok
        assert r.output_files == ({"in": "ab", "OUT": "a"} if language == Language.python else {"in": "a"})


def test_writing_around_the_output_limit_does_not_grow_the_backend(monkeypatch):
    monkeypatch.setattr(sandbox.settings, "max_output_bytes", 1000)
    monkeypatch.setattr(sandbox.settings, "max_output_files_total_bytes", 1000)
    kept = []
    real = sandbox._bounded_run
    monkeypatch.setattr(sandbox, "_bounded_run",
                        lambda *a: kept.append(real(*a)) or kept[-1])
    r = sandbox.run_case(Language.python, "open('/proc/1/fd/1','wb').write(b'x' * 3_000_000)",
                         TestCase(id="around"))
    assert r.truncated and len(r.stdout) == 1000 and len(kept[-1].stdout) < 100_000


def test_a_full_tmp_does_not_change_the_exit_code():
    src = ("import sys\ntry:\n    while True: sys.stderr.write('x' * 65536)\n"
           "except OSError:\n    pass\nsys.exit(3)")
    r = sandbox.run_case(Language.python, src, TestCase(id="tmp"))
    assert r.status == ExecStatus.runtime_error and r.exit_code == 3


def test_memory_and_process_limits_stop_a_program(monkeypatch):
    monkeypatch.setattr(sandbox.settings, "memory_limit", "64m")
    monkeypatch.setattr(sandbox.settings, "pids_limit", 16)
    hog = sandbox.run_case(Language.python, "x = []\nwhile True: x.append(bytearray(4 << 20))", TestCase(id="mem"))
    assert hog.status == ExecStatus.runtime_error
    forks = ("import os, time\nn = 0\ntry:\n    for _ in range(40):\n        if os.fork() == 0:\n"
             "            time.sleep(2); os._exit(0)\n        n += 1\nexcept OSError:\n    pass\nprint(n)")
    bomb = sandbox.run_case(Language.python, forks, TestCase(id="pids"))
    assert bomb.status == ExecStatus.ok and int(bomb.stdout) < 16


def test_links_fifos_and_folders_are_never_read_and_do_not_hang():
    src = "import os\nos.symlink('/etc/passwd', 'L'); os.mkfifo('F'); os.mkdir('D')"
    r = sandbox.run_case(Language.python, src, TestCase(id="odd", output_files=["L", "F", "D"]))
    assert r.status == ExecStatus.infra_error and r.output_files == {}
    assert all(f"'{name}' exists but could not be read" in r.stderr for name in "LFD")


def test_processes_left_behind_are_killed_before_outputs_are_read(monkeypatch):
    collect = sandbox._collect_script
    listing = 'sleep 0.3; for p in /proc/[0-9]*; do cut -d" " -f2,3 $p/stat >&2; done; '
    monkeypatch.setattr(sandbox, "_collect_script",
                        lambda outputs: collect(outputs).replace("full=ok; ", "full=ok; " + listing, 1))
    src = ("import os, time\nif os.fork() == 0:\n    for fd in (0, 1, 2): os.close(fd)\n"
           "    time.sleep(30)\ntime.sleep(0.3)")
    r = sandbox.run_case(Language.python, src, TestCase(id="bg"), timeout=20)
    assert r.status == ExecStatus.ok and "(python) Z" in r.stderr and "(python) S" not in r.stderr, r.stderr


def test_the_limits_the_program_sees():
    src = ("for name in ('cpu.max', 'memory.max', 'memory.swap.max', 'pids.max'):\n"
           "    print(open('/sys/fs/cgroup/' + name).read().strip())")
    r = sandbox.run_case(Language.python, src, TestCase(id="cg"))
    assert r.stdout.split("\n")[:4] == ["100000 100000", str(256 << 20), "0", "64"], r.stdout


def test_the_kill_is_skipped_when_pid_1_is_not_the_sandbox_wrapper():
    inner = "sleep 20 & " + sandbox._KILL_LEFTOVERS + "kill -0 $! && echo survived"
    cmd = [sandbox.settings.docker_bin, "run", "--rm", "--network", "none", "--user", "10001:10001",
           sandbox.settings.python_image, "sh", "-c", inner]
    done = subprocess.run(cmd, capture_output=True, timeout=60)
    assert done.stdout.strip() == b"survived", done.stderr


@pytest.mark.parametrize("language", list(Language))
def test_the_inspected_image_is_the_one_that_runs_and_is_recorded(language, monkeypatch):
    monkeypatch.setattr(sandbox, "_versions", {})
    ran, real = [], sandbox._bounded_run
    monkeypatch.setattr(sandbox, "_bounded_run", lambda cmd, *a: ran.append(cmd) or real(cmd, *a))
    tag = sandbox.settings.cobol_image if language == Language.cobol else sandbox.settings.python_image
    inspected = subprocess.run([sandbox.settings.docker_bin, "image", "inspect", "--format", "{{.Id}}", tag],
                               capture_output=True, text=True, timeout=30).stdout.strip()
    source = "print('hi')" if language == Language.python else (SAMPLES / "hello.cbl").read_text()
    case = TestCase(id="p", stdin="A\n")
    first = sandbox.run_case(language, source, case)
    [second] = sandbox.run_batch(language, source, [case]).results
    for r in (first, second):
        assert (r.status, r.image_id, r.attempts) == (ExecStatus.ok, inspected, 1), r.stderr
        assert r.runtime_version.startswith({"python": "Python 3.", "cobol": "cobc (GnuCOBOL) "}[language.value])
    assert all(cmd[-4] == inspected for cmd in ran)
    assert sum("--version" in cmd[-1] or "-S -V" in cmd[-1] for cmd in ran) == 1  # asked once
