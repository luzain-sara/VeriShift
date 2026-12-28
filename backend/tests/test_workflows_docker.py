"""REAL workflow execution in the sandbox through the shared runner. Python programs are hand-written
test references. Skipped unless Docker is reachable."""
import json
from pathlib import Path

import pytest

from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase
from app.workflows import execution
from tests import workflow_fixture as fx

ok, why = sandbox.docker_available()
pytestmark = pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}")
SHARED = Path(__file__).resolve().parents[2] / "samples" / "workflow" / "banking"


def real(done):
    assert {s.execution_mode for s in done.steps if s.status != "bypassed"} == {"docker"}
    return done


@pytest.mark.parametrize("scenario", fx.SCENARIOS, ids=lambda s: s["name"])
def test_both_sides_meet_the_expected_behaviour_and_agree(scenario):
    sides = [real(fx.run(fx.project_files(), side, fx.python_modules(), scenario["inputs"])[1])
             for side in ("cobol", "python")]
    for done in sides:
        fx.check(done, scenario["expect"])
    assert sides[0].final_datasets == sides[1].final_datasets


@pytest.mark.skipif(fx.BANK is None, reason="Connect's bank-batch sample is not in this checkout")
def test_connect_bank_sample_runs_on_both_sides():
    sides = [real(fx.run(fx.bank_files(), side, fx.BANK_PYTHON)[1]) for side in ("cobol", "python")]
    for done in sides:
        fx.check_bank(done)
    assert sides[0].final_datasets == sides[1].final_datasets


@pytest.mark.parametrize("name, ran, total", [
    ("all-accepted", 3, "TOTAL|0002|     3290.63|       40.63"),
    ("one-rejected", 4, "TOTAL|0002|     1112.51|       12.50"),
])
def test_the_shared_banking_workflow_through_the_runner(name, ran, total):
    """Its REJ step runs only when POST returns 4 or more (COND)."""
    files = {p.relative_to(SHARED).as_posix(): p.read_text(encoding="utf-8")
             for p in SHARED.rglob("*.*") if p.suffix in (".cbl", ".jcl")}
    scenarios = {s["id"]: s for s in json.loads((SHARED / "scenarios.json").read_text(encoding="utf-8"))}
    done = real(fx.run(files, "cobol", {}, scenarios[name]["datasets"])[1])
    assert len(done.order) == ran, [(s.step_id, s.status, s.stderr) for s in done.steps]
    assert done.final_datasets["BANK.DAILY.RPT"].rstrip() == total


def test_gnucobol_finds_an_unquoted_file_through_its_dd_variable():
    """The file is deliberately NOT called CUSTIN, so only DD_CUSTIN can lead the program to it."""
    source = """IDENTIFICATION DIVISION.
PROGRAM-ID. BINDS.
ENVIRONMENT DIVISION.
INPUT-OUTPUT SECTION.
FILE-CONTROL.
    SELECT SRC ASSIGN TO CUSTIN ORGANIZATION IS LINE SEQUENTIAL.
DATA DIVISION.
FILE SECTION.
FD SRC.
01 REC PIC X(8).
PROCEDURE DIVISION.
    OPEN INPUT SRC
    READ SRC END-READ
    DISPLAY REC
    CLOSE SRC
    STOP RUN.
"""
    case = TestCase(id="dd", files={"renamed.dat": "  AB 1.5\n"})
    result = sandbox.run_case(Language.cobol, source, case, bindings={"CUSTIN": "renamed.dat"})
    assert result.status == ExecStatus.ok, result.stderr
    assert result.stdout == "  AB 1.5\n"  # leading spaces and digits survive


@pytest.mark.parametrize("module, status", [
    ("pass\n", "completed"),  # writes nothing: the reader cannot run
    ("raise ValueError('crash')\n", "abended"),
])
def test_failures_in_the_sandbox_are_not_successes(module, status):
    candidate, done = fx.run(fx.project_files(), "python", {**fx.python_modules(), "FILTER": module})
    assert [s.status for s in real_first(done)] == [status, "not_executed"]
    assert execution.run_status(candidate, done) == "failed"


def real_first(done):
    assert done.steps[0].execution_mode == "docker"
    return done.steps


def test_the_modernization_route_previews_its_candidate_in_the_sandbox(client, monkeypatch):
    from app.workflows import modernize
    from tests.test_workflow_modernization import script
    from tests.test_workflows import finished, import_project
    modernize._cache.clear()
    script(monkeypatch)   # a SCRIPTED model answer, not Gemini; the executions are real
    project = import_project(client)
    run = finished(client, client.post(f"/api/projects/{project}/workflow-modernizations", json={}))
    assert run["status"] == "completed", run["steps"]
    assert {s["execution_mode"] for s in run["steps"]} == {"docker"}
    preview = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "candidate_run_id": run["id"],
        "datasets": {"DEMO.IN": "007\n"}}))
    assert preview["candidate_sha256"] == run["candidate_sha256"]
    assert preview["datasets"]["DEMO.OUT"]["content"] == "00007\n"
