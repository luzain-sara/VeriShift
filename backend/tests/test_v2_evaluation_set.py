"""Integrity of the v2 held-out dataset and its runner. Nothing here evaluates VeriShift: no extractor,
mutation operator or model is run on these programs. COBOL is not executed."""
import functools
import importlib.util
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from app.executor import sandbox
from app.schemas import CompileResult, ExecResult, Language

FOLDER = Path(__file__).resolve().parents[2] / "evaluation" / "v2"
_spec = importlib.util.spec_from_file_location("run_v2_evaluation", FOLDER / "run_evaluation.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


# The dataset as frozen at commit 2529261. A different value means the data changed: that is a new dataset.
DATASET_SHA256 = "460e16a4f4dc1294e67b9f0dfd49bc79f409688cc570e0269f1188f26559eabc"


def test_the_frozen_files_match_the_manifest():
    assert runner.check_manifest() == DATASET_SHA256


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
    program = runner.load("settlement")
    export = tmp_path / "export.json"
    export.write_text(json.dumps({"run": {"test_cases": [{"id": "g1", "stdin": "A|1|1|1\nEND\n"}]}}),
                      encoding="utf-8")
    record = runner.submitted_suite("settlement", str(export), program)
    assert [c.id for c in record["cases"]] == ["g1"] and record["run"] is None
    leaked = tmp_path / "list.json"
    leaked.write_text(json.dumps([program["suites"]["heldout"][0].model_dump(mode="json")]), encoding="utf-8")
    assert runner.submitted_suite("settlement", str(leaked), program)["heldout_inputs_present"] == ["H01"]


# ---------- the runner's bookkeeping, with a STAND-IN sandbox (nothing below is an evaluation) ----------

host = functools.lru_cache(maxsize=None)(runner._host)  # the same programs and inputs recur across tests

@pytest.fixture
def stand_in(monkeypatch):
    """Answers "COBOL" with the hand-derived lines and runs Python on the host, labelled docker so that
    the report code can be exercised. Only this test uses it; its output goes to a temporary folder."""
    programs = {name: runner.load(name) for name in runner.PROGRAMS}
    broken: set[str] = set()

    def result(case, stdout, status="ok"):
        return ExecResult(test_case_id=case.id, status=status, exit_code=0 if status == "ok" else 1,
                          stdout=stdout, duration_ms=2, execution_mode="docker")

    def run_batch(language, source, cases, **kwargs):
        compile_result = None
        if language == Language.cobol:
            program = next(p for p in programs.values() if p["cobol"] == source)
            if program["name"] in broken:
                raise RuntimeError("the daemon went away")
            by_stdin = {c.stdin: program["expected"][c.id] for suite in program["suites"].values() for c in suite}
            compile_result = CompileResult(status="ok", duration_ms=5)
            outputs = [result(c, "\n".join(by_stdin[c.stdin]) + "\n") for c in cases]
        else:
            outputs = []
            for c in cases:
                out = host(source, c.stdin)
                outputs.append(result(c, "\n".join(runner.observed(out)) + "\n",
                                      "runtime_error" if out.startswith("exit ") else "ok"))
        return SimpleNamespace(results=outputs, compile=compile_result, execution_mode="docker")

    monkeypatch.setattr(sandbox, "docker_available", lambda *a: (True, "stand-in"))
    monkeypatch.setattr(sandbox, "run_batch", run_batch)
    monkeypatch.setattr(runner, "image_id", lambda image: "sha256:stand-in")
    monkeypatch.setattr(runner, "PROGRAMS", ("daily_accrual", "settlement"))
    return SimpleNamespace(programs=programs, broken=broken)


def evaluate(monkeypatch, tmp_path, *arguments):
    out = tmp_path / "results"
    monkeypatch.setattr("sys.argv", ["run_evaluation.py", "--output", str(out), *arguments])
    code = runner.main()
    [written] = out.glob("*.json")
    return code, json.loads(written.read_text(encoding="utf-8"))


def test_the_report_records_provenance_and_the_submitted_run(stand_in, monkeypatch, tmp_path):
    program = stand_in.programs["settlement"]
    export = {"run": {"id": 7, "status": "completed", "cobol_source": program["cobol"],
                      "python_source": program["reference"],
                      "test_cases": [c.model_dump(mode="json") for c in program["suites"]["initial"]],
                      "unsupported_constructs": [{"construct": "SORT"}],
                      "evidence": {"execution_mode": "mock", "limitations": ["a limit"], "mutation": {
                          "execution_mode": "mock", "total": 1, "killed": 0, "survived": 1, "mutants": [
                              {"id": "M1", "operator": "boundary", "status": "survived", "killed_by": []}]}}},
              "provenance": {"gemini": {"repair_models": ["m-repair"]}}}
    path = tmp_path / "export.json"
    path.write_text(json.dumps(export), encoding="utf-8")
    code, report = evaluate(monkeypatch, tmp_path, "--suite", f"settlement={path}", "--model", "m-translate")

    assert code == 0 and report["complete"] and report["execution_mode"] == "docker"
    assert report["dataset_sha256"] == DATASET_SHA256 and len(report["harness_sha256"]) == 64
    assert report["images"] == {"cobol": "sha256:stand-in", "python": "sha256:stand-in"}
    assert report["model"]["translation_model"] == "m-translate" and report["model"]["token_usage"] is None
    entry = report["programs"]["settlement"]
    assert entry["compile"]["status"] == "ok" and entry["execution_ms"] > 0
    assert set(entry["suites_info"]) == {"initial", "heldout", "submitted:0.export.json"}
    assert all(len(i["suite_sha256"]) == 64 for i in entry["suites_info"].values())
    assert {d["status"] for d in entry["suites"]["heldout"].values()} == {"detected"}
    assert len(entry["suites"]["heldout"]["settlement-D01"]["defect_sha256"]) == 64
    [given] = entry["submitted"]
    assert given["run"]["execution_mode"] == "mock" and given["run"]["cobol_matches_dataset"] is True
    assert given["run"]["mutation"]["outcomes"][0]["status"] == "survived"
    assert given["run"]["unsupported_constructs"] and given["run"]["limitations"] == ["a limit"]
    assert given["run"]["repair_models"] == ["m-repair"] and len(given["run"]["candidate_sha256"]) == 64
    assert given["candidate_against_cobol"]["heldout"]["mismatched"] == []
    assert entry["independent"] is None


def test_a_failure_in_one_program_keeps_the_others(stand_in, monkeypatch, tmp_path):
    stand_in.broken.add("daily_accrual")
    code, report = evaluate(monkeypatch, tmp_path)
    assert code == 1 and report["complete"]
    assert report["programs"]["daily_accrual"] == {"status": "failed", "error": "RuntimeError: the daemon went away"}
    assert report["programs"]["settlement"]["status"] == "scored"


def test_independent_defects_are_reported_apart(stand_in, monkeypatch, tmp_path):
    here = tmp_path / "eval"
    shutil.copytree(FOLDER / "programs", here / "programs")
    shutil.copy(FOLDER / "manifest.json", here / "manifest.json")
    shutil.copy(FOLDER / "run_evaluation.py", here / "run_evaluation.py")
    folder = here / "independent" / "settlement"
    folder.mkdir(parents=True)
    (folder / "crash.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    entry = {"id": "IND-1", "file": "crash.py", "category": "crash", "description": "exits", "author": "tester"}
    (folder / "defects.json").write_text(json.dumps([entry]), encoding="utf-8")
    monkeypatch.setattr(runner, "HERE", here)
    code, report = evaluate(monkeypatch, tmp_path)
    scored = report["programs"]["settlement"]
    assert code == 0 and len(scored["suites"]["heldout"]) == 8
    outcome = scored["independent"]["heldout"]["IND-1"]
    assert outcome["status"] == "execution_error" and outcome["author"] == "tester"
    assert outcome["errors"]["H01"]["status"] == "runtime_error"

    (folder / "defects.json").write_text(json.dumps([entry | {"file": "../../manifest.json"}]), encoding="utf-8")
    with pytest.raises(ValueError, match="outside its folder"):
        runner.independent_defects("settlement")
