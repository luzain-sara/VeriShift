"""The integration scripts in tools/ stay usable: fixtures resolve, the seeded defect is visible to
the suite it is run with, and missing Docker is reported as not run. Host Python only; no COBOL."""
import json
from pathlib import Path
import subprocess
import sys

from app.executor import sandbox

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import v2_compile_check  # noqa: E402
import v2_live_repair  # noqa: E402


def test_every_compile_fixture_exists_and_its_copybooks_resolve():
    for folder, program in v2_compile_check.FIXTURES:
        assert "PROGRAM-ID" in v2_compile_check.expanded(folder, program)


def test_compile_check_without_docker_is_not_run(monkeypatch, capsys):
    monkeypatch.setattr(sandbox, "docker_available", lambda *a: (False, "no docker here"))
    assert v2_compile_check.main() == 2
    assert capsys.readouterr().out.startswith("NOT RUN")


def test_the_live_repair_suite_exposes_the_seeded_defect():
    """The seeded candidate must differ from the correct reference on some case of the suite."""
    seeded = v2_live_repair.seeded_candidate()
    correct = v2_live_repair.PYTHON.read_text(encoding="utf-8")

    def output(source, stdin):
        return subprocess.run([sys.executable, "-I", "-c", source], input=stdin, capture_output=True,
                              text=True, timeout=30, check=True).stdout

    cases = json.loads(v2_live_repair.SUITE.read_text(encoding="utf-8"))
    differing = [c["id"] for c in cases if output(seeded, c["stdin"]) != output(correct, c["stdin"])]
    assert differing == ["T-003", "T-005", "T-007", "T-009"]
