"""REAL sandbox runs of a multi-program COBOL application against a multi-module Python candidate.
Only the handwritten fixtures in this file are executed. Skipped unless Docker is reachable."""
import json
import subprocess
from functools import partial
from types import SimpleNamespace

import pytest

from app.executor import sandbox
from app.pipeline.contracts import Budget, RuleContract
from app import pipeline_runtime
from app.governance import sha as approval_sha
from app.main import app
from app.pipeline.intelligence import IntelligenceError
from app.pipeline.mutation import mutate
from app.pipeline.review import observed_execution
from app.pipeline.verification import verify
from app.pipeline_runtime.executor import SandboxExecutor
from app.projects.dependencies import resolve_module
from app.reports import ComparisonPolicy
from app.schemas import ExecuteRequest, Language, TestCase
from fastapi.testclient import TestClient
from tests.conftest import approval
from tests.test_pipeline_runtime import api, gemini, wait as _wait  # noqa: F401 - fixtures
from tests.test_v2_governance import Repairer as FakeRepair, propose
from tests.test_v2_projects import new_project

ok, why = sandbox.docker_available()
pytestmark = pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}")


wait = partial(_wait, seconds=180)  # real containers: one per case for every mutant


def fixed(text):
    return "".join("       " + line + "\n" for line in text.splitlines())


PROJECT = {
    "src/BILL.cbl": fixed("""IDENTIFICATION DIVISION.
PROGRAM-ID. BILL.
DATA DIVISION.
WORKING-STORAGE SECTION.
COPY WSDAYS.
01 FEE PIC 9(3).
PROCEDURE DIVISION.
    ACCEPT DAYS-LATE.
    CALL "PENALTY" USING DAYS-LATE FEE.
    DISPLAY FEE.
    STOP RUN."""),
    "src/PENALTY.cbl": fixed("""IDENTIFICATION DIVISION.
PROGRAM-ID. PENALTY.
DATA DIVISION.
LINKAGE SECTION.
COPY WSDAYS.
01 FEE PIC 9(3).
PROCEDURE DIVISION USING DAYS-LATE FEE.
    IF DAYS-LATE > 30
        MOVE 500 TO FEE
    ELSE
        MOVE 0 TO FEE
    END-IF.
    GOBACK."""),
    "copy/WSDAYS.cpy": "       01 DAYS-LATE PIC 9(3).\n",
}
ENTRY = "src/BILL.cbl"


def candidate(threshold=30, imported="fees.penalty"):
    return (f"# verishift: python-bundle entry=main.py\n"
            f"# verishift: file=main.py\n"
            f"from {imported} import fee\n"
            f'print(f"{{fee(int(input())):03d}}")\n'
            f"# verishift: file=fees/penalty.py\n"
            f"def fee(days):\n"
            f"    return 500 if days > {threshold} else 0\n")


BILL = 'from penalty import fee\nprint(f"{fee(int(input())):03d}")\n'
PENALTY = "def fee(days):\n    return 500 if days > 30 else 0\n"


def translation():
    """What the scripted model returns for PROJECT: one module per program, lines relative to each."""
    cobol_line = next(n for n, line in enumerate(linked().splitlines(), 1) if "IF DAYS-LATE > 30" in line)
    return {"explanation": "Synthetic, not real Gemini output.",
            "modules": [{"path": "bill.py", "source": BILL}, {"path": "penalty.py", "source": PENALTY}],
            "rules": [{"id": "R-LATE", "description": "late fee", "cobol_lines": [cobol_line], "python_lines": [],
                       "python_first": PENALTY.splitlines()[1], "python_last": PENALTY.splitlines()[1],
                       "condition": "days > 30", "expected_behavior": "500", "boundaries": ["days = 30"]}]}


CASES = [TestCase(id=f"D{d}", stdin=f"{d}\n") for d in (10, 30, 31)]
POLICY = ComparisonPolicy(allowed_normalizations=["crlf_to_lf"])


def linked():
    out = resolve_module(PROJECT, ENTRY)
    assert out["supported"], out["issues"]
    return out["source"]


def compare(python, cases=CASES, budget=None):
    return verify(linked(), python, cases, execute=SandboxExecutor(), policy=POLICY, budget=budget or Budget())


def test_linked_cobol_and_bundled_python_behave_the_same():
    report = compare(candidate())
    assert (report.matched, report.total) == (3, 3), report.model_dump_json()
    assert [c.cobol.stdout.strip() for c in report.cases] == ["000", "000", "500"]


def test_a_wrong_helper_module_is_a_mismatch():
    report = compare(candidate(threshold=29))
    assert [c.verdict for c in report.cases] == ["match", "mismatch", "match"]


def test_a_missing_local_module_fails_and_never_matches():
    report = compare(candidate(imported="fees.absent"))
    assert report.matched == 0 and "ModuleNotFoundError" in report.cases[0].python.stderr


@pytest.mark.parametrize("broken", [candidate().replace("def fee(days):", "def fee(days:"),
                                    candidate().replace("file=fees/penalty.py", "file=../penalty.py")])
def test_a_bundle_that_cannot_be_loaded_counts_as_not_executed(broken):
    report = compare(broken)
    assert report.matched == 0 and observed_execution(report)["coverage"] == "partial"


def test_a_mutant_in_a_helper_module_runs_and_is_killed():
    python, budget = candidate(), Budget(max_mutants=3)
    line = python.splitlines().index("    return 500 if days > 30 else 0") + 1
    rule = RuleContract(id="R", description="late fee", cobol_lines=(1,), python_lines=(line,),
                        condition="days > 30", expected_behavior="500")
    baseline = compare(python, budget=budget)
    result = mutate(python, [rule], CASES, baseline=baseline, execute=SandboxExecutor(), policy=POLICY,
                    budget=budget)
    boundary = next(m for m in result.report.mutants if m.operator == "comparison_boundary")
    assert (boundary.status, boundary.killed_by) == ("killed", ["D30"])


def test_batch_mode_compiles_and_runs_both_sides():
    for language, source in ((Language.cobol, linked()), (Language.python, candidate())):
        request = ExecuteRequest(language=language, source=source, test_cases=CASES, mode="batch")
        response = SandboxExecutor()(request, budget=Budget())
        assert [r.stdout.strip() for r in response.results] == ["000", "000", "500"], response.model_dump_json()


def test_project_run_is_approved_and_any_module_change_retires_the_approval(api, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)  # the gemini fixture fakes it
    project, snapshot = new_project(api, [{"path": p, "content": c} for p, c in PROJECT.items()])
    body = {"name": "multi", "project_id": project, "snapshot_id": snapshot, "module_path": ENTRY,
            "python_source": candidate(), "test_cases": [c.model_dump(mode="json") for c in CASES]}
    created = api.post("/api/runs", json=body)
    assert created.status_code == 201, created.text
    run = wait(api, created.json()["id"])
    assert run["status"] == "completed" and run["evidence"]["execution_mode"] == "docker", run["progress"]
    assert run["cobol_source"] == linked() and run["python_source"] == candidate()
    assert run["evidence"]["verification"]["matched"] == 3
    response = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert response.status_code == 201, response.json()
    assert api.get(f"/api/runs/{run['id']}/export").json()["latest_human_decision"] == "approve"

    # what was verified cannot be re-pointed afterwards
    api.patch(f"/api/runs/{run['id']}", json={"project_id": 999, "snapshot_id": 999, "module_path": "x",
                                              "source_map": []})
    now = api.get(f"/api/runs/{run['id']}").json()
    assert all(now[k] == run[k] for k in ("project_id", "snapshot_id", "module_path", "source_map"))

    edit = {"python_source": candidate(threshold=29), "editor": "r"}  # only the helper module differs
    assert api.post(f"/api/runs/{run['id']}/candidate", json=edit).status_code in (200, 201)
    wait(api, run["id"])  # the edit queued a re-verification; it must not outlive this test
    assert api.get(f"/api/runs/{run['id']}/export").json()["latest_human_decision"] == "needs_changes"


def test_repair_keeps_the_module_layout(api, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
    project, snapshot = new_project(api, [{"path": p, "content": c} for p, c in PROJECT.items()])
    run = wait(api, api.post("/api/runs", json={
        "name": "multi", "project_id": project, "snapshot_id": snapshot, "module_path": ENTRY,
        "python_source": candidate(threshold=29),
        "test_cases": [c.model_dump(mode="json") for c in CASES]}).json()["id"])
    assert run["evidence"], (run["status"], run["progress"])
    assert run["evidence"]["verification"]["mismatched"] == 1, run["progress"]
    flattened = "def fee(days):\n    return 500 if days > 30 else 0\nprint(f\"{fee(int(input())):03d}\")\n"
    model = FakeRepair(monkeypatch, flattened)
    refused = propose(api, run["id"])
    assert refused.status_code == 502, refused.text
    assert refused.json()["detail"]["code"] == "invalid_proposal"
    assert refused.json()["detail"]["error"] == "module_layout_changed"
    model.candidate = candidate()
    accepted = propose(api, run["id"])
    assert accepted.status_code in (200, 201), accepted.text


FILE_PROJECT = {
    "MAIN.cbl": fixed("""IDENTIFICATION DIVISION.
PROGRAM-ID. MAIN.
PROCEDURE DIVISION.
    CALL "COPYRATE".
    STOP RUN."""),
    "COPYRATE.cbl": fixed("""IDENTIFICATION DIVISION.
PROGRAM-ID. COPYRATE.
ENVIRONMENT DIVISION.
INPUT-OUTPUT SECTION.
FILE-CONTROL.
    SELECT IN-FILE ASSIGN TO "rate.txt" ORGANIZATION LINE SEQUENTIAL.
    SELECT OUT-FILE ASSIGN TO "out.txt" ORGANIZATION LINE SEQUENTIAL.
DATA DIVISION.
FILE SECTION.
FD IN-FILE.
01 IN-LINE PIC X(3).
FD OUT-FILE.
01 OUT-LINE PIC X(3).
PROCEDURE DIVISION.
    OPEN INPUT IN-FILE OUTPUT OUT-FILE.
    READ IN-FILE.
    MOVE IN-LINE TO OUT-LINE.
    WRITE OUT-LINE.
    CLOSE IN-FILE OUT-FILE.
    GOBACK."""),
}


def test_declared_input_and_output_files_work_from_a_helper_module():
    linked_source = resolve_module(FILE_PROJECT, "MAIN.cbl")["source"]
    python = ("# verishift: python-bundle entry=main.py\n# verishift: file=main.py\n"
              "from io_rate import copy\ncopy()\n# verishift: file=io_rate.py\n"
              "def copy():\n    with open('rate.txt') as source, open('out.txt', 'w') as out:\n"
              "        out.write(source.readline())\n")
    case = TestCase(id="f", files={"rate.txt": "042\n"}, output_files=["out.txt"])
    report = verify(linked_source, python, [case], execute=SandboxExecutor(), policy=POLICY, budget=Budget())
    assert report.matched == 1, report.model_dump_json()
    assert report.cases[0].python.output_files == {"out.txt": "042\n"}


def test_linked_programs_are_translated_verified_challenged_and_approved(api, gemini, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
    gemini.models.generate_content = lambda **kw: SimpleNamespace(usage_metadata=None, text=json.dumps(translation()))
    project, snapshot = new_project(api, [{"path": p, "content": c} for p, c in PROJECT.items()])
    run = wait(api, api.post("/api/runs", json={
        "name": "auto", "project_id": project, "snapshot_id": snapshot, "module_path": ENTRY,
        "test_cases": [c.model_dump(mode="json") for c in CASES]}).json()["id"])
    assert run["status"] == "completed", (run["progress"], run["evidence"])
    assert run["python_source"].startswith("# verishift: python-bundle entry=bill.py")
    assert run["evidence"]["verification"]["matched"] == 3
    killed = [m for m in run["evidence"]["mutation"]["mutants"] if m["status"] == "killed"]
    assert any(m["rule_ids"] == ["R-LATE"] and "D30" in m["killed_by"] for m in killed), run["evidence"]["mutation"]
    assert any(n.startswith("Module correspondence: ") for n in run["evidence"]["limitations"])
    response = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert response.status_code == 201, response.json()

    edit = {"python_source": run["python_source"].replace("days > 30", "days >= 31"), "editor": "r"}
    assert api.post(f"/api/runs/{run['id']}/candidate", json=edit).status_code in (200, 201)
    again = wait(api, run["id"])
    assert again["evidence"]["verification"]["matched"] == 3, again["progress"]
    assert any(n.startswith("Module correspondence: ") for n in again["evidence"]["limitations"])


def test_reverification_without_gemini_runs_in_docker_and_needs_a_new_approval(gemini, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)

    def no_gateway(**kwargs):
        raise IntelligenceError("configuration", "not configured")

    monkeypatch.setattr(pipeline_runtime, "GoogleGeminiGateway", no_gateway)
    with TestClient(app) as api:
        project, snapshot = new_project(api, [{"path": p, "content": c} for p, c in PROJECT.items()])
        run = api.post("/api/runs", json={"name": "r", "project_id": project, "snapshot_id": snapshot,
                                          "module_path": ENTRY, "python_source": candidate(),
                                          "test_cases": [c.model_dump(mode="json") for c in CASES]}).json()
        first = None
        for _ in range(2):  # a new run cannot start without a model; re-verification can, twice
            accepted = api.post(f"/api/runs/{run['id']}/reverify", json={
                "expected_candidate_sha256": approval_sha(candidate())})
            assert accepted.status_code == 202, accepted.text
            now = wait(api, run["id"])
            assert now["status"] == "completed", now["progress"]
            assert now["evidence"]["execution_mode"] == "docker"
            assert now["evidence"]["verification"]["matched"] == 3
            body = approval(api, run["id"])
            if first:
                assert api.post(f"/api/runs/{run['id']}/reviews", json=first).status_code == 409
            assert api.post(f"/api/runs/{run['id']}/reviews", json=body).status_code == 201
            first = body
