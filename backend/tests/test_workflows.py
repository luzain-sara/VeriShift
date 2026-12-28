"""Workflow parsing, ordering, execution semantics and routes. Programs that run here are the
hand-written test programs, outside Docker; COBOL execution is in test_workflows_docker.py."""
import json
import time

import pytest

from app.schemas import ExecResult, ExecStatus, Language
from app.workflows import engine, plan as planner
from app.workflows.jcl import parse
from tests import workflow_fixture as fx


def build(change=None, **files):
    project = fx.project_files()
    for path, content in files.items():
        project[path] = content
    if change:
        path, old, new = change
        assert old in project[path]
        project[path] = project[path].replace(old, new)
    return planner.build(project)


def codes(built):
    return {i["code"] for i in built["issues"]}


def test_manifest_workflow_parses_in_dependency_order():
    built = build()
    assert built["supported"], built["issues"]
    assert [(j.name, j.after, j.max_rc) for j in built["plan"].jobs] == [("FILTER", [], 0), ("TOTAL", ["FILTER"], 4)]
    assert set(built["sources"]) == {"FILTER", "TOTAL"}
    assert built["inputs"] == {"DEMO.IN": "010\n020\n"}
    out = built["plan"].jobs[0].steps[0].dds[1]
    assert (out.dsn, out.mode, out.line) == ("DEMO.MID", "out", 4)


def manifest(change) -> str:
    data = json.loads(json.dumps(fx.MANIFEST))
    change(data)
    return json.dumps(data)


@pytest.mark.parametrize("change, expected", [
    (("cbl/TOTAL.cbl", "PROGRAM-ID. TOTAL.", "PROGRAM-ID. OTHER."), "missing_program"),
    (("cbl/TOTAL.cbl", "COPY NUMREC.", "COPY NOSUCH."), "missing_copybook"),
    (("jcl/TOTAL.jcl", "DSN=DEMO.MID", "DSN=DEMO.NOWHERE"), "missing_input_dataset"),
    (("jcl/TOTAL.jcl", "DSN=DEMO.OUT", "DSN=DEMO.MID"), "ambiguous_producer"),
    (("jcl/TOTAL.jcl", "//SYSOUT", "//   DD DSN=A.B,DISP=SHR\n//SYSOUT"), "unsupported_jcl"),
    (("jcl/TOTAL.jcl", "EXEC PGM=TOTAL", "EXEC PROC=TOTAL"), "unsupported_jcl"),
    (("jcl/TOTAL.jcl", "DSN=DEMO.OUT,", "DSN=DEMO.OUT(+1),"), "unsupported_jcl"),
    (("jcl/TOTAL.jcl", "//OUT DD", "//OTHER DD"), "missing_dd"),
    (("cbl/TOTAL.cbl", '01 WS-EOF PIC X VALUE "N".', '01 WS-EOF PIC X VALUE "N".\n01 IN PIC X(8).'),
     "unsupported_construct"),
])
def test_blocking_problems_are_reported_with_codes(change, expected):
    built = build(change)
    assert not built["supported"] and expected in codes(built), built["issues"]


@pytest.mark.parametrize("change, expected", [
    (lambda m: m["links"].clear(), "manifest_mismatch"),
    (lambda m: m["links"].append({"from": "TOTAL", "to": "FILTER", "dataset": "DEMO.OUT"}), "manifest_mismatch"),
    (lambda m: m["jobs"][1]["steps"][0].update(program="FILTER"), "manifest_mismatch"),
    (lambda m: (m["jobs"][0].update(order=2), m["jobs"][1].update(order=1)), "manifest_mismatch"),
    (lambda m: m["jobs"][0].update(after=["TOTAL"]), "dependency_cycle"),
    (lambda m: m.update(unresolved=["program X not found"]), "unknown_scheduler_dependency"),
    (lambda m: m.update(schema_version="2"), "invalid_manifest"),
])
def test_the_manifest_is_checked_against_the_jcl(change, expected):
    built = build(**{"manifest.json": manifest(change)})
    assert not built["supported"] and expected in codes(built), built["issues"]


def test_job_order_is_not_guessed_from_file_names():
    project = fx.project_files()
    del project["manifest.json"]
    assert "unknown_scheduler_dependency" in codes(planner.build(project))


def test_duplicate_program_is_ambiguous():
    project = fx.project_files()
    project["cbl/COPY2.cbl"] = project["cbl/TOTAL.cbl"]
    assert "ambiguous_program" in codes(planner.build(project))


def test_cond_syntax():
    job, issues = parse("//J JOB\n//A EXEC PGM=P\n//B EXEC PGM=P,COND=((4,LT),(0,NE,A),EVEN)\n", "j.jcl")
    assert not issues
    step = job["steps"][1]
    assert [(t["code"], t["op"], t["step"]) for t in step["cond"]] == [(4, "LT", None), (0, "NE", "A")]
    assert step["even"] and not step["only"]


def two_steps(cond):
    built = planner.build({"j.jcl": f"//J JOB\n//A EXEC PGM=P\n//B EXEC PGM=P{cond}\n",
                           "p.cbl": "IDENTIFICATION DIVISION.\nPROGRAM-ID. P.\nPROCEDURE DIVISION.\n    STOP RUN.\n"})
    assert built["supported"], built["issues"]
    return built


@pytest.mark.parametrize("cond, first_rc, states", [
    ("", 4, ["succeeded", "succeeded"]),
    (",COND=(4,LT)", 4, ["succeeded", "succeeded"]),          # 4 < 4 false: runs
    (",COND=(4,LT)", 8, ["succeeded", "skipped_condition"]),  # 4 < 8 true: bypassed
    (",COND=(0,NE,A)", 4, ["succeeded", "skipped_condition"]),
    ("", 1, ["abended", "not_reached"]),                      # 1 is a crash, not a return code
    (",COND=EVEN", 139, ["abended", "succeeded"]),
    (",COND=ONLY", 0, ["succeeded", "skipped_condition"]),
])
def test_return_codes_and_conditions(cond, first_rc, states):
    built = two_steps(cond)

    def run(language, source, case, bindings=None):
        rc = first_rc if case.id == "J.A" else 0
        return ExecResult(test_case_id=case.id, status=ExecStatus.ok if rc == 0 else ExecStatus.runtime_error,
                          exit_code=rc, execution_mode="mock")

    result = engine.execute(built["plan"], built["sources"], Language.cobol, {}, run_step=run)
    assert [s["state"] for s in result["steps"]] == states
    assert result["status"] == ("failed" if "abended" in states else "completed")


@pytest.mark.parametrize("status, expected", [(ExecStatus.infra_error, "incomplete"),
                                              (ExecStatus.timeout, "failed"),
                                              (ExecStatus.compile_error, "failed")])
def test_a_step_that_did_not_finish_blocks_dependents(status, expected):
    built = build()
    result = engine.execute(
        built["plan"], built["sources"], Language.cobol, fx.SCENARIOS[0]["inputs"],
        run_step=lambda language, source, case, **_: ExecResult(test_case_id=case.id, status=status,
                                                           execution_mode="mock"))
    assert result["status"] == expected
    assert [s["state"] for s in result["steps"]][1:] == ["not_reached"]


def test_missing_required_output_fails_the_step():
    built = build()
    result = engine.execute(
        built["plan"], built["sources"], Language.cobol, fx.SCENARIOS[0]["inputs"],
        run_step=lambda language, source, case, **_: ExecResult(test_case_id=case.id, status=ExecStatus.ok,
                                                           exit_code=0, execution_mode="mock"))
    assert result["status"] == "failed" and result["steps"][0]["state"] == "missing_output"


@pytest.mark.parametrize("scenario", fx.SCENARIOS, ids=lambda s: s["name"])
def test_python_workflow_hands_datasets_between_jobs(scenario):
    built = build()
    result = engine.execute(built["plan"], fx.python_modules(), Language.python, scenario["inputs"],
                            run_step=fx.local_python)
    fx.check(result, scenario["expect"])
    second = result["steps"][1]
    if second["state"] == "succeeded":
        made = result["steps"][0]["outputs"][0]
        assert (second["inputs"][0]["from"], second["inputs"][0]["sha256"]) == ("FILTER.RUN", made["sha256"])


@pytest.mark.skipif(fx.BANK is None, reason="Connect's bank-batch sample is not in this checkout")
def test_connect_bank_sample_is_accepted_and_its_python_reference_matches_expected_outputs():
    built = planner.build(fx.bank_files())
    assert built["supported"], built["issues"]
    assert [j.name for j in built["plan"].jobs] == ["DLYEXTR", "DLYINT", "DLYRPT"]
    fx.check_bank(engine.execute(built["plan"], fx.BANK_PYTHON, Language.python, built["inputs"],
                                 run_step=fx.local_python))


@pytest.mark.parametrize("bindings", [{"../X": "a"}, {"IN": "../a"}, {"IN": "/etc/passwd"}])
def test_the_sandbox_refuses_unsafe_bindings(bindings):
    from app.executor import sandbox
    from app.schemas import TestCase
    result = sandbox.run_case(Language.python, "print(1)", TestCase(id="t"), bindings=bindings,
                              runner=lambda *a, **k: pytest.fail("nothing may be started"))
    assert result.status == ExecStatus.infra_error and result.attempts == 0


def test_a_candidate_id_from_another_project_or_lane_is_refused(client, monkeypatch):
    from app.executor import sandbox
    monkeypatch.setattr(sandbox, "run_case", fx.local_python)
    first, second = import_project(client), import_project(client)
    original = finished(client, client.post("/api/workflow-runs", json={"project_id": first, "lane": "original"}))
    made = finished(client, client.post("/api/workflow-runs", json={
        "project_id": first, "lane": "modernized", "candidate": {
            "plan": client.get(f"/api/projects/{first}/workflow").json()["plan"], "modules": fx.python_modules()}}))
    for project, candidate in ((first, original["id"]), (second, made["id"])):
        response = client.post("/api/workflow-runs", json={
            "project_id": project, "lane": "modernized", "candidate_run_id": candidate})
        assert response.json()["detail"]["code"] == "candidate_not_found", response.text
    assert client.get(f"/api/workflow-runs/{made['id']}").json() == made


def test_hostile_projects_are_refused_quickly():
    started = time.monotonic()
    blank = fx.project_files()["cbl/TOTAL.cbl"].replace("PROCEDURE DIVISION.", "\n" * 60_000 + "PROCEDURE DIVISION.")
    assert build(**{"cbl/TOTAL.cbl": blank})["supported"]
    many = manifest(lambda m: m.update(jobs=m["jobs"] * 2000))
    assert "invalid_manifest" in codes(build(**{"manifest.json": many}))
    steps = "//J JOB\n" + "//S EXEC PGM=P\n" * 20_000
    assert "unsupported_jcl" in codes(planner.build({"j.jcl": steps}))
    assert time.monotonic() - started < 20


def test_a_run_has_a_total_output_limit(monkeypatch):
    monkeypatch.setattr(engine, "MAX_RUN_CHARS", 10)
    built = build()
    result = engine.execute(built["plan"], fx.python_modules(), Language.python, built["inputs"],
                            run_step=fx.local_python)
    assert result["status"] == "failed"
    assert [s["state"] for s in result["steps"]] == ["succeeded", "invalid_output"]
    assert result["steps"][1]["outputs"] == [] and result["steps"][1]["stdout"] == ""


def test_dd_names_cannot_leave_the_work_folder():
    _, issues = parse("//J JOB\n//A EXEC PGM=P\n//../X DD DSN=A.B,DISP=SHR\n", "j.jcl")
    assert [i["code"] for i in issues] == ["unsupported_jcl"]


# ----- routes -----

def import_project(client):
    project = client.post("/api/projects", json={"name": f"bank-{time.monotonic_ns()}"}).json()
    files = [{"path": p, "content": c} for p, c in fx.project_files().items()]
    response = client.post(f"/api/projects/{project['id']}/import", json={"files": files})
    assert response.status_code == 201, response.text
    return project["id"]


def finished(client, response):
    assert response.status_code == 202, response.text
    for _ in range(600):
        run = client.get(f"/api/workflow-runs/{response.json()['id']}").json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.05)
    raise AssertionError("workflow run did not finish")


def test_routes_run_a_submitted_candidate_and_keep_its_history(client, monkeypatch):
    from app.executor import sandbox
    monkeypatch.setattr(sandbox, "run_case", fx.local_python)
    project = import_project(client)
    analysis = client.get(f"/api/projects/{project}/workflow").json()
    assert analysis["supported"], analysis["issues"]
    scenario = fx.SCENARIOS[0]
    modules = fx.python_modules()
    broken = {**modules, "TOTAL": "raise ValueError('seeded defect')\n"}
    body = {"project_id": project, "lane": "modernized", "inputs": scenario["inputs"]}
    bad = finished(client, client.post("/api/workflow-runs", json={
        **body, "candidate": {"plan": analysis["plan"], "modules": broken}}))
    assert bad["status"] == "failed" and bad["steps"][1]["state"] == "abended"
    good = finished(client, client.post("/api/workflow-runs", json={
        **body, "candidate": {"plan": analysis["plan"], "modules": modules}}))
    fx.check(good, scenario["expect"])
    assert good["progress"] == {"done": 2, "total": 2} and good["environment"] == "python-sandbox"
    assert good["candidate_sha256"] != bad["candidate_sha256"]
    again = finished(client, client.post("/api/workflow-runs", json={**body, "candidate_run_id": good["id"]}))
    assert again["candidate_sha256"] == good["candidate_sha256"]
    assert client.get(f"/api/workflow-runs/{bad['id']}").json()["steps"] == bad["steps"]
    assert len(client.get(f"/api/projects/{project}/workflow-runs").json()) == 3


@pytest.mark.parametrize("body, code", [
    ({"lane": "modernized"}, "invalid_candidate"),
    ({"lane": "original", "inputs": {"DEMO.EXTRA": "1"}}, "invalid_inputs"),
    ({"lane": "modernized", "candidate_run_id": 999}, "candidate_not_found"),
])
def test_routes_refuse_bad_requests(client, body, code):
    project = import_project(client)
    response = client.post("/api/workflow-runs", json={"project_id": project, **body})
    assert response.json()["detail"]["code"] == code, response.text
