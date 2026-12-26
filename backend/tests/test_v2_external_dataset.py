"""The external dataset loader and its report, using only the SYNTHETIC example in evaluation/v2.

All tests but the last replace the sandbox with a STAND-IN that runs the synthetic Python on the host.
The last one needs real Docker."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from app.executor import sandbox
from app.schemas import CompileResult, ExecResult, Language
from tests.test_v2_evaluation_set import FOLDER, runner

external = runner.external_dataset
EXAMPLE = FOLDER / "example_dataset"
BROKEN = "       IDENTIFICATION DIVISION.\n       PROGRAM-ID. BROKEN.\n       PROCEDURE DIVISION.\n           MOVE 1 TO WS-NOT-DECLARED.\n"


@pytest.fixture
def dataset(tmp_path):
    """A private copy of the synthetic example, and its manifest as a dict to edit."""
    folder = tmp_path / "data"
    shutil.copytree(EXAMPLE, folder)

    def write(manifest):
        (folder / "dataset.json").write_text(json.dumps(manifest), encoding="utf-8")

    return SimpleNamespace(folder=folder, write=write,
                           manifest=json.loads((folder / "dataset.json").read_text(encoding="utf-8")))


@pytest.fixture
def stand_in(monkeypatch):
    """"COBOL" answers with what the synthetic reference prints; a source using WS-NOT-DECLARED does not
    compile. Python runs on the host. Results are labelled docker only to exercise the report code."""
    reference = (EXAMPLE / "doubling" / "reference.py").read_text(encoding="utf-8")

    def run_batch(language, source, cases, **kwargs):
        compiled = None
        if language == Language.cobol:
            compiled = CompileResult(status="compile_error" if "WS-NOT-DECLARED" in source else "ok", stderr="", duration_ms=1)
            source = reference
        results = []
        for case in cases:
            if compiled and compiled.status != "ok":
                results.append(ExecResult(test_case_id=case.id, status="compile_error", execution_mode="docker"))
                continue
            done = subprocess.run([sys.executable, "-I", "-c", source], input=case.stdin, capture_output=True,
                                  text=True, timeout=30)
            results.append(ExecResult(
                test_case_id=case.id, status="ok" if done.returncode == 0 else "runtime_error",
                exit_code=done.returncode, stdout=done.stdout, execution_mode="docker",
                stderr=done.stderr.replace("<string>", "/src/program.py")))
        return SimpleNamespace(results=results, compile=compiled, execution_mode="docker")

    monkeypatch.setattr(sandbox, "docker_available", lambda *a: (True, "stand-in"))
    monkeypatch.setattr(sandbox, "run_batch", run_batch)
    monkeypatch.setattr(runner, "image_id", lambda image: "sha256:stand-in")


def evaluate(monkeypatch, tmp_path, folder, *arguments):
    out = tmp_path / "results"
    monkeypatch.setattr("sys.argv", ["run_evaluation.py", "--dataset", str(folder), "--output", str(out), *arguments])
    code = runner.main()
    [written] = out.glob("external-*.json")
    return code, json.loads(written.read_text(encoding="utf-8"))


# ---------- structure ----------

def test_the_example_validates_and_nothing_runs(monkeypatch, capsys):
    monkeypatch.setattr(sandbox, "run_batch", lambda *a, **k: pytest.fail("--validate must not execute"))
    monkeypatch.setattr("sys.argv", ["run_evaluation.py", "--dataset", str(EXAMPLE), "--validate"])
    assert runner.main() == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["nothing_was_executed"] and shown["programs"]["doubling"]["supported"]
    assert external.load(EXAMPLE)["manifest"].synthetic is True


def _program(manifest):
    return manifest["programs"][0]


@pytest.mark.parametrize("change, message", [
    (lambda m: m.update(schema_version="2"), "schema_version"),
    (lambda m: m.update(autor="x"), "autor"),
    (lambda m: m.pop("author"), "author"),
    (lambda m: _program(m).update(source="../outside.cbl"), "outside the dataset"),
    (lambda m: _program(m).update(source="doubling/reference.py"), "expected a file ending"),
    (lambda m: _program(m).update(cases="doubling/missing.json"), "does not exist"),
    (lambda m: m["programs"].append(dict(_program(m))), "duplicate program name"),
    (lambda m: _program(m)["candidates"].pop(0), "defects need a reference"),
    (lambda m: _program(m)["candidates"][2].pop("category"), "needs a category"),
    (lambda m: _program(m)["candidates"].append(dict(_program(m)["candidates"][1])), "duplicate candidate id"),
])
def test_bad_manifests_are_refused(dataset, change, message):
    change(dataset.manifest)
    dataset.write(dataset.manifest)
    with pytest.raises(external.DatasetError, match=message):
        external.load(dataset.folder)


@pytest.mark.parametrize("cases, message", [
    ([], "1 to 500"),
    ([{"id": "a", "expected_stout": "x"}], "expected_stout"),
    ([{"id": "a"}, {"id": "a"}], "duplicate case id"),
    ([{"id": "a", "stdin": 5}], "stdin"),
])
def test_bad_cases_are_refused(dataset, monkeypatch, cases, message):
    (dataset.folder / "doubling" / "cases.json").write_text(json.dumps(cases), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["run_evaluation.py", "--dataset", str(dataset.folder)])
    with pytest.raises(SystemExit, match="invalid dataset.*" + message):
        runner.main()


def test_host_execution_is_not_offered_for_external_data(monkeypatch):
    monkeypatch.setattr("sys.argv", ["run_evaluation.py", "--dataset", str(EXAMPLE), "--consistency"])
    with pytest.raises(SystemExit, match="on the host"):
        runner.main()


def test_without_docker_nothing_is_written(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sandbox, "docker_available", lambda *a: (False, "test"))
    monkeypatch.setattr("sys.argv", ["run_evaluation.py", "--dataset", str(EXAMPLE), "--output", str(tmp_path)])
    assert runner.main() == 2 and list(tmp_path.iterdir()) == []
    assert "NOT RUN" in capsys.readouterr().out


# ---------- the report ----------

def test_the_report_records_results_hashes_and_provenance(stand_in, dataset, monkeypatch, tmp_path):
    code, report = evaluate(monkeypatch, tmp_path, dataset.folder)
    assert code == 0 and report["complete"] and report["result_schema"] == "external-1"
    given = report["dataset"]
    assert given["name"] == "synthetic-loader-example" and given["synthetic"] is True
    folder = dataset.folder.resolve()
    if folder.is_relative_to(external.ROOT):  # pytest's temporary folder may be inside the repository
        assert given["location"] == folder.relative_to(external.ROOT).as_posix() and given["committed"] is False
    else:
        assert given["location"] == "outside the repository" and given["committed"] is None
    # no local paths in a results file
    assert not any(json.dumps(str(p))[1:-1] in json.dumps(report) for p in (external.ROOT, folder))
    assert "doubling/FACTOR.cpy" in given["files"] and len(given["sha256"]) == 64
    assert set(report["harness_sha256"]) == {"run_evaluation.py", "external_dataset.py"}
    entry = report["programs"]["doubling"]
    assert entry["status"] == "scored" and entry["compile"]["status"] == "ok"
    assert len(entry["cases"]["suite_sha256"]) == 64 and entry["cases"]["with_expected"] == 2
    statuses = {k: v["status"] for k, v in entry["candidates"].items()}
    assert statuses == {"reference": "matches", "rewrite": "matches", "D01": "detected"}
    assert entry["candidates"]["D01"]["witnesses"] == ["hundred"]
    assert all(len(v["sha256"]) == 64 for v in entry["candidates"].values())
    assert entry["execution"] == {"status": "real_sandbox", "configured_mode": "docker",
                                  "case_executions_attempted": 8, "case_executions_ran": 8}
    assert report["summary"]["compile_errors"] == report["summary"]["execution_errors"] == []


def test_each_kind_of_failure_is_recorded_separately(stand_in, dataset, monkeypatch, tmp_path):
    folder, manifest = dataset.folder, dataset.manifest
    (folder / "broken.cbl").write_text(BROKEN, encoding="utf-8")
    (folder / "calls.cbl").write_text(BROKEN.replace("MOVE 1 TO WS-NOT-DECLARED", 'CALL "ELSEWHERE"'), encoding="utf-8")
    (folder / "wrong.json").write_text(json.dumps([{"id": "a", "stdin": "2\nEND\n", "expected_stdout": "RESULT|5"}]),
                                       encoding="utf-8")
    (folder / "syntax.py").write_text("def broken(:\n", encoding="utf-8")
    (folder / "crash.py").write_text("raise ValueError('boom')\n", encoding="utf-8")
    good = _program(manifest)
    good["candidates"] += [{"id": "syntax", "file": "syntax.py", "kind": "candidate"},
                           {"id": "crash", "file": "crash.py", "kind": "candidate"},
                           {"id": "raised", "file": "raised.py", "kind": "candidate"}]
    (folder / "raised.py").write_text("compile('(', 'x', 'exec')\n", encoding="utf-8")
    cases = json.loads((folder / "doubling" / "cases.json").read_text(encoding="utf-8"))
    (folder / "doubling" / "cases.json").write_text(json.dumps(
        cases + [{"id": "reserved", "files": {"program.py": "x"}}]), encoding="utf-8")
    manifest["programs"] += [
        {"name": "uncompilable", "source": "broken.cbl", "cases": "doubling/cases.json"},
        {"name": "external-call", "source": "calls.cbl", "cases": "doubling/cases.json"},
        {"name": "wrong-expectation", "source": good["source"], "copybooks": good["copybooks"], "cases": "wrong.json",
         "candidates": good["candidates"][:3]}]
    dataset.write(manifest)

    code, report = evaluate(monkeypatch, tmp_path, folder)
    programs, summary = report["programs"], report["summary"]
    assert code == 1 and report["complete"]
    assert {k: v["status"] for k, v in programs.items()} == {
        "doubling": "scored", "uncompilable": "compile_error", "external-call": "unsupported",
        "wrong-expectation": "not_scored"}
    assert summary["compile_errors"] == ["doubling/syntax", "uncompilable"]
    assert summary["execution_errors"] == ["doubling/crash", "doubling/raised"]  # a SyntaxError it raised itself
    # COBOL and five candidates ran both cases. The file that does not parse was launched and ran none of its code.
    execution = programs["doubling"]["execution"]
    assert (execution["case_executions_attempted"], execution["case_executions_ran"]) == (14, 12)
    assert "external-call" in summary["unsupported"] and "doubling/case reserved" in summary["unsupported"]
    assert summary["not_scored"] == ["wrong-expectation"]
    # nothing ran for a program that did not compile or cannot be resolved
    assert programs["uncompilable"]["execution"]["status"] == "not_run"
    assert programs["uncompilable"]["candidates"] == {}
    assert programs["external-call"]["execution"]["case_executions_attempted"] == 0
    wrong = programs["wrong-expectation"]
    assert wrong["disagreements"][0]["cobol"] == "RESULT|4\n" and list(wrong["candidates"]) == ["reference"]


def test_a_submitted_suite_is_measured_against_external_defects(stand_in, dataset, monkeypatch, tmp_path):
    cobol = external.load(dataset.folder)["programs"][0]["resolved"]["source"]
    export = {"run": {"id": 3, "status": "completed", "cobol_source": cobol,
                      "python_source": (dataset.folder / "doubling" / "rewrite.py").read_text(encoding="utf-8"),
                      "test_cases": [{"id": "g1", "stdin": "4\nEND\n"}]}}
    path = tmp_path / "export.json"
    path.write_text(json.dumps(export), encoding="utf-8")
    code, report = evaluate(monkeypatch, tmp_path, dataset.folder, "--suite", f"doubling={path}")
    assert code == 0
    [given] = report["programs"]["doubling"]["submitted"]
    assert given["defects"]["D01"]["status"] == "undetected"  # its one input is below the boundary
    assert given["run"]["cobol_matches_dataset"] is True and given["heldout_inputs_present"] == []
    assert given["candidate_against_cobol"]["status"] == "matches" and len(given["suite_sha256"]) == 64


def test_an_infrastructure_failure_is_neither_a_detection_nor_a_program_error(stand_in, dataset, monkeypatch,
                                                                             tmp_path):
    working = sandbox.run_batch
    defect = (dataset.folder / "doubling" / "defect_01.py").read_text(encoding="utf-8")

    def run_batch(language, source, cases, **kwargs):
        batch = working(language, source, cases, **kwargs)
        if source == defect:  # one case of the defect could not be run
            batch.results[0] = ExecResult(test_case_id=cases[0].id, status="infra_error", execution_mode="docker")
        return batch

    monkeypatch.setattr(sandbox, "run_batch", run_batch)
    code, report = evaluate(monkeypatch, tmp_path, dataset.folder)
    program, summary = report["programs"]["doubling"], report["summary"]
    assert program["candidates"]["D01"]["status"] == "infrastructure_error"  # although the other case differs
    assert summary["infrastructure_errors"] == ["doubling/D01"]
    assert summary["execution_errors"] == summary["compile_errors"] == []
    assert program["execution"]["case_executions_ran"] == 7


# ---------- real Docker ----------

def test_real_evaluation_of_the_example(dataset, monkeypatch, tmp_path):
    """REAL GnuCOBOL and sandboxed Python: needs `sh sandbox/build.sh`."""
    available, why = sandbox.docker_available()
    if not available:
        pytest.skip(f"Docker unavailable: {why}")
    folder, manifest = dataset.folder, dataset.manifest
    (folder / "broken.cbl").write_text(BROKEN, encoding="utf-8")
    (folder / "syntax.py").write_text("def broken(:\n", encoding="utf-8")
    _program(manifest)["candidates"].append({"id": "syntax", "file": "syntax.py", "kind": "candidate"})
    manifest["programs"].append({"name": "uncompilable", "source": "broken.cbl", "cases": "doubling/cases.json"})
    dataset.write(manifest)
    code, report = evaluate(monkeypatch, tmp_path, folder)
    good, bad = report["programs"]["doubling"], report["programs"]["uncompilable"]
    assert good["status"] == "scored", good
    assert {k: v["status"] for k, v in good["candidates"].items()} == {
        "reference": "matches", "rewrite": "matches", "D01": "detected", "syntax": "compile_error"}
    assert good["execution"]["status"] == "real_sandbox" and good["execution"]["case_executions_ran"] == 8
    assert bad["status"] == "compile_error" and bad["compile"]["stderr"]
    assert bad["execution"] == {"status": "not_run", "configured_mode": "docker",
                                "case_executions_attempted": 2, "case_executions_ran": 0}
    assert code == 1
