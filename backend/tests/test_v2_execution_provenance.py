"""The configured sandbox must never be reported as proof that something ran.

A report's execution_mode is stamped from the runner before any program starts. These tests cover
what the API says about what was observed. Docker is MOCKED except in the two tests that say
otherwise: one points the real runner at an executable that does not exist, one needs real Docker."""
import json
import subprocess
from pathlib import Path

import pytest

from app import governance, db, provenance
from app.config import settings
from app.executor import sandbox
from app.pipeline.contracts import ComparisonPolicy
from app.pipeline.review import NOTHING_EXECUTED, build_review_report, observed_execution
from app.pipeline.verification import report_from_results
from app.schemas import ExecResult, ExecStatus, TestCase
from tests.fakedocker import mounts, not_started, ran
from tests.pipeline.test_core_integration import candidate_source
from tests.test_pipeline_runtime import CASES, RULE, api, create, gemini, store, wait  # noqa: F401 - fixtures
from tests.test_v2_governance import Repairer, mismatched, propose  # noqa: F401 - fixture
from tests.conftest import approval

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
SAME = "print('same')\n"  # nothing to mutate, so a matching run needs no Gemini call


def scripted(outcome):
    """A fake docker: outcome(language, stdin) is 'ok', 'crash', 'compile_error' or 'no_start'."""
    def run(cmd, **kw):
        if cmd[1] != "run":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        source = next(mounts(cmd)["/src"][0].iterdir())
        result = outcome("python" if source.suffix == ".py" else "cobol", kw["input"].decode())
        if result == "no_start":
            return not_started(cmd, 125, b"docker: daemon error")
        if result == "compile_error":
            return ran(cmd, sandbox.COMPILE_FAIL_EXIT, err=b"program.cbl:1: error: synthetic")
        if result == "crash":
            return ran(cmd, 1, err=b"Traceback: synthetic")
        return ran(cmd, out=b"same\n")
    return run


def views(api, rid):
    export = api.get(f"/api/runs/{rid}/export").json()
    evidence = api.get(f"/api/runs/{rid}/evidence").json()
    assert export["provenance"]["execution"] == export["evidence_view"]["execution"] == evidence["execution"]
    return export, evidence["execution"]


def approve(api, rid):
    return api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid)).status_code


def test_docker_unavailable_is_not_reported_as_execution(api, monkeypatch):
    """The real runner and a docker executable that does not exist."""
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
    monkeypatch.setattr(settings, "docker_bin", "no-such-docker")
    run = wait(api, create(api, python_source=candidate_source(30), business_rules=[RULE])["id"])
    assert run["status"] == "failed"
    assert run["progress"]["message"].startswith("No program was executed")
    export, execution = views(api, run["id"])
    assert execution["status"] == "not_run" and execution["configured_mode"] == "docker"
    assert (execution["coverage"], execution["cases_total"], execution["cases_executed"]) == ("none", 2, 0)
    assert execution["verification"] == {"total": 2, "matched": 0, "mismatched": 0, "errored": 2}
    assert [c["verdict"] for c in execution["failing_cases"]] == ["infra_error"] * 2
    assert "No program was executed" in export["notice"]
    # the stamp and the real failure reason are both kept
    assert run["evidence"]["execution_mode"] == "docker"
    assert "docker not available" in run["evidence"]["verification"]["cases"][0]["cobol"]["stderr"]
    assert NOTHING_EXECUTED in run["evidence"]["limitations"]
    review = build_review_report(store.get(run["id"]))
    assert review["real_execution"] is False and review["notice"] == NOTHING_EXECUTED
    assert [r["execution_mode"] for r in export["provenance"]["rules"]] == [None]
    assert export["provenance"]["extraction"]["execution_mode"] is None
    proposals = api.get(f"/api/runs/{run['id']}/test-proposals").json()
    assert proposals["evidence_current"] is True and proposals["execution_mode"] is None
    assert approve(api, run["id"]) == 409


def test_execution_that_was_never_attempted(api):
    run = create(api, test_cases=None)
    export, execution = views(api, run["id"])
    assert execution == {"status": "not_run", "configured_mode": None, "coverage": "none", "cases_total": 0,
                         "cases_executed": 0, "verification": None, "failing_cases": []}
    assert export["notice"] is None and export["evidence_view"]["execution_modes"] == []
    # there is no candidate to name, so no hash sent with an approval can match
    assert api.post(f"/api/runs/{run['id']}/reviews", json={
        "reviewer": "r", "decision": "approve", "expected_candidate_sha256": "0" * 64}).status_code == 409


@pytest.mark.parametrize("outcome, status, coverage, executed, verdicts", [
    # both programs ran and the candidate crashed: executed, and the failure is preserved
    (lambda lang, stdin: "crash" if lang == "python" else "ok", "mock", "complete", 2, ["python_error"] * 2),
    # the COBOL never compiled; only the Python side ran
    (lambda lang, stdin: "compile_error" if lang == "cobol" else "ok", "mock", "partial", 0, ["cobol_error"] * 2),
    # one case of two could not be started
    (lambda lang, stdin: "no_start" if lang == "python" and "|60" in stdin else "ok", "mock", "partial", 1,
     ["infra_error"]),
    (lambda lang, stdin: "no_start", "not_run", "none", 0, ["infra_error"] * 2),
    (lambda lang, stdin: "compile_error" if lang == "cobol" else "no_start", "not_run", "none", 0,
     ["infra_error"] * 2),
], ids=["candidate-crashes", "cobol-does-not-compile", "one-case-not-started", "nothing-starts",
        "nothing-runs-at-all"])
def test_failed_and_incomplete_execution(api, monkeypatch, outcome, status, coverage, executed, verdicts):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", scripted(outcome))
    run = wait(api, create(api, python_source=SAME)["id"])
    assert run["status"] == "failed" and "cannot be approved" in run["progress"]["message"]
    export, execution = views(api, run["id"])
    assert (execution["status"], execution["coverage"], execution["cases_executed"]) == (status, coverage, executed)
    assert execution["configured_mode"] == "mock"
    assert [c["verdict"] for c in execution["failing_cases"]] == verdicts
    assert ("Execution was incomplete" in export["notice"]) == (coverage == "partial")
    assert ("No program was executed" in export["notice"]) == (coverage == "none")
    assert approve(api, run["id"]) == 409


def test_mock_execution_stays_labelled_mock(api, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", scripted(lambda lang, stdin: "ok"))
    run = wait(api, create(api, python_source=SAME)["id"])
    export, execution = views(api, run["id"])
    assert (execution["status"], execution["configured_mode"], execution["coverage"]) == ("mock", "mock", "complete")
    assert "NOT produced by real sandbox execution" in export["notice"]
    assert run["progress"]["message"].startswith("Human review required")
    assert approve(api, run["id"]) == 409  # mock evidence is labelled, and cannot be approved

    # The same complete records, stamped by the real runner, are what real_sandbox means.
    with db.connect() as c:
        stored = db.row_to_dict(c.execute("SELECT * FROM runs WHERE id = ?", (run["id"],)).fetchone())
    real = json.loads(json.dumps(stored).replace('"execution_mode": "mock"', '"execution_mode": "docker"'))
    real["evidence_seal"] = governance.evidence_seal(real)  # as if the pipeline had published it
    summary = provenance.execution_summary(real)
    assert (summary["status"], summary["coverage"], summary["cases_executed"]) == ("real_sandbox", "complete", 2)


@pytest.mark.parametrize("outcome, status, mode, errored", [
    (lambda lang, stdin: "no_start", "not_executed", None, 2),
    (lambda lang, stdin: "no_start" if "|60" in stdin else "ok", "incomplete", "mock", 1),
], ids=["nothing-ran", "one-case-missing"])
def test_reverification_after_repair_reports_what_ran(api, mismatched, monkeypatch, outcome, status, mode, errored):
    Repairer(monkeypatch)
    proposal = propose(api, mismatched).json()
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", scripted(outcome))
    api.post(f"/api/runs/{mismatched}/repair-proposals/{proposal['id']}/apply",
             json={"editor": "asha", "expected_candidate_sha256": proposal["base_sha256"]})
    wait(api, mismatched)
    [done] = api.get(f"/api/runs/{mismatched}/repair-proposals").json()
    after = done["verification_after"]
    assert (after["status"], after["execution_mode"], after["errored"]) == (status, mode, errored)


def test_the_published_fixtures_show_each_state():
    def response(name):
        return json.loads((SAMPLES.parent / "docs" / "v2" / "fixtures" / f"{name}.json").read_text(
            encoding="utf-8"))["response"]

    unrun = response("evidence_nothing_executed")
    assert unrun["execution"]["status"] == "not_run" and unrun["execution"]["configured_mode"] == "docker"
    assert unrun["evidence"]["execution_mode"] == "docker" and unrun["execution"]["coverage"] == "none"
    assert response("rules_nothing_executed")["execution_mode"] is None
    assert response("test_proposals_nothing_executed")["execution_mode"] is None
    partial = response("evidence_incomplete_mock")["execution"]
    assert (partial["coverage"], partial["cases_executed"], partial["cases_total"]) == ("partial", 1, 2)
    for name, status in (("repair_not_executed_mock", "not_executed"), ("repair_incomplete_mock", "incomplete")):
        assert response(name)[0]["verification_after"]["status"] == status
    assert response("repair_stale_candidate")["detail"]["code"] == "stale_candidate"
    assert response("edit_stale_candidate")["detail"].startswith("stale")


def test_successful_real_execution(api, monkeypatch):
    """REAL Docker: needs `sh sandbox/build.sh`. The candidate differs on purpose, so no Gemini call."""
    available, why = sandbox.docker_available()
    if not available:
        pytest.skip(f"Docker unavailable: {why}")
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
    run = wait(api, create(api, cobol_source=(SAMPLES / "hello.cbl").read_text(),
                           python_source="print('different')\n",
                           test_cases=[{"id": "c", "stdin": "WORLD\n", "origin": "initial"}])["id"])
    assert run["status"] == "completed"
    export, execution = views(api, run["id"])
    assert (execution["status"], execution["configured_mode"], execution["coverage"]) == (
        "real_sandbox", "docker", "complete")
    assert execution["verification"] == {"total": 1, "matched": 0, "mismatched": 1, "errored": 0}
    assert export["notice"] is None
    assert run["evidence"]["verification"]["cases"][0]["cobol"]["stdout"].strip() == "HELLO WORLD"


_PARSE_FAILURE = '  File "/src/program.py", line 1\n    def broken(:\n               ^\nSyntaxError: invalid syntax\n'
_RAISED = 'Traceback (most recent call last):\n  File "/src/program.py", line 1, in <module>\nSyntaxError: x\n'


@pytest.mark.parametrize("stderr, executed", [(_PARSE_FAILURE, 0), (_RAISED, 1)], ids=["does-not-parse", "raised"])
def test_a_file_that_does_not_parse_is_not_counted_as_executed(stderr, executed):
    cobol = ExecResult(test_case_id="c", status=ExecStatus.ok, exit_code=0, execution_mode="docker")
    python = ExecResult(test_case_id="c", status=ExecStatus.runtime_error, exit_code=1, stderr=stderr,
                        execution_mode="docker")
    report = report_from_results("source", "candidate", [TestCase(id="c")], cobol_results=[cobol],
                                 python_results=[python], policy=ComparisonPolicy())
    observed = observed_execution(report)
    assert (observed["cases_executed"], observed["coverage"]) == (executed, "complete" if executed else "partial")
    assert report.matched == 0
