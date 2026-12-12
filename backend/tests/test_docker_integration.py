"""REAL end-to-end sandbox tests. Skipped unless Docker is reachable.
Prereq: sh sandbox/build.sh"""
from pathlib import Path
import pytest
from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase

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
