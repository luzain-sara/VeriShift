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


@pytest.mark.parametrize("side", ["cobol", "python"])
@pytest.mark.parametrize("case", fx.SKIP_CASES)
def test_skip_propagation_in_the_sandbox(case, side):
    files, numbers, expected = fx.SKIP_CASES[case]
    fx.check_skips(real(fx.run(files(), side, fx.python_modules(), {"DEMO.IN": numbers})[1]), expected)


@pytest.mark.skipif(fx.CONDITIONAL is None, reason="Connect's conditional-batch sample is not in this checkout")
@pytest.mark.parametrize("side", ["cobol", "python"])
@pytest.mark.parametrize("scenario", ["validation-fails", "validation-passes"])
def test_connect_conditional_sample_through_the_public_routes(client, scenario, side):
    from tests.test_workflows import finished
    project = client.post("/api/projects", json={"name": f"cond-{scenario}-{side}"}).json()["id"]
    files = [{"path": p, "content": c} for p, c in fx.conditional_files().items()]
    assert client.post(f"/api/projects/{project}/import", json={"files": files}).status_code == 201
    body = {"project_id": project, "side": side, "datasets": fx.conditional_scenarios()[scenario]}
    if side == "python":
        body["modules"] = fx.CONDITIONAL_PYTHON
    run = finished(client, client.post("/api/workflow-runs", json=body))
    assert run["status"] == "completed", run["steps"]
    validate, total = run["steps"]
    assert validate["execution_mode"] == "docker"
    assert validate["stdout"] == fx.conditional_expected(f"{scenario}.VALIDATE.sysout.txt")
    if scenario == "validation-fails":
        assert (validate["state"], validate["rc"]) == ("succeeded", 8)
        assert (total["status"], total["state"], total["reason"], total["rc"]) == (
            "bypassed", "skipped_condition", "condition_false", None)
        assert "DEMO.VAL.TOTAL" not in run["datasets"]
    else:
        assert (validate["state"], validate["rc"], total["state"], total["rc"]) == ("succeeded", 0, "succeeded", 0)
        assert total["execution_mode"] == "docker"
        assert total["stdout"] == fx.conditional_expected("validation-passes.TOTAL.sysout.txt")
        made = run["datasets"]["DEMO.VAL.TOTAL"]
        assert made["content"] == fx.conditional_expected("validation-passes.DEMO.VAL.TOTAL.txt")
        assert made["from"] == "VALJOB.TOTAL" and int(made["content"]) == 350


@pytest.mark.skipif(fx.CONDITIONAL is None, reason="Connect's conditional-batch sample is not in this checkout")
def test_conditional_batch_without_txnin_blocks_a_lenient_translation_and_accepts_an_equivalent_one(client, capsys):
    from tests.test_workflows import finished
    project = client.post("/api/projects", json={"name": "cond-absent"}).json()["id"]
    files = [{"path": p, "content": c} for p, c in fx.conditional_files().items()]
    assert client.post(f"/api/projects/{project}/import", json={"files": files}).status_code == 201

    def start(side, **body):
        return finished(client, client.post("/api/workflow-runs", json={"project_id": project, "side": side, **body}))

    def review(run):
        return client.get(f"/api/workflow-runs/{run['id']}/review").json()

    missing = {"absent_datasets": ["DEMO.VAL.TXN"], "scenario_id": "no-input"}
    original = start("cobol", **missing)
    with capsys.disabled():  # the actual workflow-level evidence, readable as a CI annotation
        seen = [{k: s[k] for k in ("step_id", "status", "rc", "stdout", "stderr")} for s in original["steps"]]
        print("\n::notice title=conditional absent TXNIN (GnuCOBOL)::"
              + json.dumps({"steps": seen, "datasets": sorted(original["datasets"])}))
    validate, total = original["steps"]
    assert validate["execution_mode"] == "docker" and validate["status"] == "abended", original["steps"]
    assert total["status"] == "bypassed"
    lenient = start("python", **missing, modules={name: "pass\n" for name in fx.CONDITIONAL_PYTHON})
    assert "missing_input_discrepancy" in [b["code"] for b in review(lenient)["blockers"]], review(lenient)

    fixed = start("python", **missing, modules=fx.CONDITIONAL_PYTHON)
    for wanted in review(fixed)["required_scenarios"]:
        if not wanted["absent"]:
            body = {"datasets": wanted["datasets"], "scenario_id": wanted["scenario_id"]}
            start("cobol", **body)
            start("python", **body, candidate_run_id=fixed["id"])
    found = review(fixed)
    with capsys.disabled():
        print("\n::notice title=conditional corrected candidate::" + json.dumps(
            {"eligible": found["eligible"], "blockers": found["blockers"],
             "python": [[s["step_id"], s["status"], s["rc"], s["stdout"]] for s in fixed["steps"]]}))
    assert found["eligible"], found
