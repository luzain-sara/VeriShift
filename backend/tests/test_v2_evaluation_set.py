"""Integrity of the v2 held-out dataset and its runner. Nothing here evaluates VeriShift: no extractor,
mutation operator or model is run on these programs. COBOL is not executed."""
import importlib.util
import json
from pathlib import Path

import pytest

from app.executor import sandbox

FOLDER = Path(__file__).resolve().parents[2] / "evaluation" / "v2"
_spec = importlib.util.spec_from_file_location("run_v2_evaluation", FOLDER / "run_evaluation.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


def test_the_frozen_files_match_the_manifest():
    assert runner.check_manifest()


@pytest.mark.parametrize("name", runner.PROGRAMS)
def test_each_program_is_self_consistent(name):
    program = runner.load(name)
    suites = program["suites"]
    ids = [c.id for c in suites["initial"]] + [c.id for c in suites["heldout"]]
    assert set(program["expected"]) <= set(ids)
    assert not {c.stdin for c in suites["initial"]} & {c.stdin for c in suites["heldout"]}
    assert all(c.stdin.endswith("END\n") for suite in suites.values() for c in suite)
    assert " COPY " not in f" {program['cobol']}"  # copybooks expanded for the single-file sandbox
    outcome = runner.consistency(name)
    assert outcome["reference_differs_from_expected"] == {}
    # no seeded defect is equivalent on the held-out cases
    assert len(outcome["defects_differing_from_expected"]["heldout"]) == outcome["defects"] == 8


def test_without_docker_nothing_is_reported(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sandbox, "docker_available", lambda *a: (False, "test"))
    monkeypatch.setattr("sys.argv", ["run_evaluation.py", "--output", str(tmp_path)])
    assert runner.main() == 2 and list(tmp_path.iterdir()) == []
    assert "NOT RUN" in capsys.readouterr().out


def test_a_suite_can_be_taken_from_a_run_export(tmp_path):
    export = tmp_path / "export.json"
    export.write_text(json.dumps({"run": {"test_cases": [{"id": "g1", "stdin": "A|1|1|1\nEND\n"}]}}),
                      encoding="utf-8")
    suites = runner._extra_suites([f"settlement={export}"])
    assert [c.id for c in suites["settlement"]["export"]] == ["g1"]
    with pytest.raises(SystemExit):
        runner._extra_suites(["unknown=x.json"])
