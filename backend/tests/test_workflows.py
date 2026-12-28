"""Parser, shared runner and routes. Programs that run here are hand-written test programs, outside
Docker; real execution is in test_workflows_docker.py."""
import json
import time
from pathlib import Path

import pytest

from app.pipeline.workflow_contracts import WorkflowGraph
from app.schemas import ExecResult, ExecStatus, Language, TestCase
from app.workflows import execution, graph
from tests import workflow_fixture as fx

SHARED = Path(__file__).resolve().parents[2] / "samples" / "workflow" / "banking"


def build(change=None, **files):
    project = fx.project_files()
    project.update(files)
    if change:
        path, old, new = change
        assert old in project[path], old
        project[path] = project[path].replace(old, new)
    return graph.intake(project)


def refused(found, text):
    assert found.prepared is None and any(text in p for p in found.problems), found.problems


def essentials(parsed: WorkflowGraph):
    """What execution depends on; refs and notes are not compared."""
    return (
        [(j.id, [(s.id, s.program, s.source_path, s.after_abend,
                  s.run_when and s.run_when.model_dump(exclude_defaults=True),
                  [(b.dd, b.mode, b.dataset) for b in s.bindings]) for s in j.steps]) for j in parsed.jobs],
        sorted((d.name, d.external) for d in parsed.datasets),
        sorted((e.before, e.after, e.kind, e.inferred, e.max_return_code) for e in parsed.dependencies))


def test_the_parser_reproduces_the_shared_example_graph():
    files = {p.relative_to(SHARED).as_posix(): p.read_text(encoding="utf-8")
             for p in SHARED.rglob("*.*") if p.suffix in (".cbl", ".jcl")}
    expected = WorkflowGraph.model_validate_json((SHARED / "workflow.graph.json").read_text(encoding="utf-8"))
    found = graph.intake(files)
    assert found.prepared is not None, found.problems
    assert essentials(found.prepared.graph) == essentials(expected)


def test_manifest_workflow():
    found = build()
    assert found.prepared is not None, found.problems
    assert found.prepared.plan.job_order == ("FILTER", "TOTAL")
    edge = found.prepared.graph.dependencies[0]
    assert (edge.kind, edge.inferred, edge.max_return_code) == ("dataset", True, 4)
    assert found.defaults == {"DEMO.IN": "010\n020\n"}


@pytest.mark.parametrize("change, text", [
    (("cbl/TOTAL.cbl", "PROGRAM-ID. TOTAL.", "PROGRAM-ID. OTHER."), "no COBOL source"),
    (("cbl/TOTAL.cbl", "COPY NUMREC.", "COPY NOSUCH."), "unresolved or unsupported source"),
    (("jcl/TOTAL.jcl", "DSN=DEMO.MID", "DSN=DEMO.NOWHERE"), "no earlier producer"),
    (("jcl/TOTAL.jcl", "DSN=DEMO.OUT", "DSN=DEMO.MID"), "created more than once"),
    (("jcl/TOTAL.jcl", "//SYSOUT", "//   DD DSN=A.B,DISP=SHR\n//SYSOUT"), "concatenation"),
    (("jcl/TOTAL.jcl", "EXEC PGM=TOTAL", "EXEC PROC=TOTAL"), "no procedures"),
    (("jcl/TOTAL.jcl", "DSN=DEMO.OUT,", "DSN=DEMO.OUT(+1),"), "GDG"),
    (("jcl/TOTAL.jcl", "//NUMOUT DD", "//OTHER DD"), "does not bind"),
    (("cbl/TOTAL.cbl", '01 WS-EOF PIC X VALUE "N".', '01 WS-EOF PIC X VALUE "N".\n01 NUMIN PIC X(8).'),
     "not a fixed DD name"),
])
def test_blocking_problems_are_reported(change, text):
    refused(build(change), text)


def manifest(change) -> str:
    data = json.loads(json.dumps(fx.MANIFEST))
    change(data)
    return json.dumps(data)


@pytest.mark.parametrize("change, text", [
    (lambda m: m["links"].clear(), "links do not list"),
    (lambda m: m["links"].append({"from": "TOTAL", "to": "FILTER", "dataset": "DEMO.OUT"}), "not in the JCL"),
    (lambda m: m["jobs"][1]["steps"][0].update(program="FILTER"), "differ from its JCL"),
    (lambda m: (m["jobs"][0].update(order=2), m["jobs"][1].update(order=1)), "is ordered before"),
    (lambda m: m["jobs"][0].update(after=["TOTAL"]), "cycle"),
    (lambda m: m.update(unresolved=["program X not found"]), "unresolved dependency"),
    (lambda m: m.update(schema_version="2"), "workflow manifest"),
])
def test_the_manifest_is_checked_against_the_jcl(change, text):
    refused(build(**{"manifest.json": manifest(change)}), text)


def two_steps(cond: str):
    return {"j.jcl": f"//J JOB\n//A EXEC PGM=P\n//B EXEC PGM=P{cond}\n",
            "p.cbl": "IDENTIFICATION DIVISION.\nPROGRAM-ID. P.\nPROCEDURE DIVISION.\n    STOP RUN.\n"}


def test_cond_is_negated_into_run_when():
    found = graph.intake(two_steps(",COND=((4,GT,A),(8,LE),EVEN)"))
    assert found.prepared is not None, found.problems
    step = found.prepared.plan.steps[1]
    assert step.after_abend == "even"
    assert step.run_when.model_dump(exclude_defaults=True) == {"not_of": {"any_of": (
        {"step": "J.A", "relation": "lt", "value": 4}, {"step": "J.A", "relation": "ge", "value": 8})}}


def scripted(codes: dict[str, int] | None = None, status: ExecStatus | None = None, **extra):
    def run_step(language, source, case, **_):
        rc = (codes or {}).get(case.id, 0)
        fields = {"status": status or (ExecStatus.ok if rc == 0 else ExecStatus.runtime_error),
                  "exit_code": None if status else rc, "execution_mode": "mock", **extra}
        return ExecResult(test_case_id=case.id, **fields)
    return run_step


@pytest.mark.parametrize("cond, first_rc, statuses", [
    ("", 4, ["completed", "completed"]),
    (",COND=(4,LT)", 4, ["completed", "completed"]),     # 4 < 4 false: runs
    (",COND=(4,LT)", 8, ["completed", "bypassed"]),      # 4 < 8 true: bypassed
    (",COND=(0,NE,A)", 4, ["completed", "bypassed"]),
    ("", 134, ["abended", "bypassed"]),
    (",COND=EVEN", 139, ["abended", "completed"]),
    (",COND=ONLY", 0, ["completed", "bypassed"]),
])
def test_return_codes_and_conditions(cond, first_rc, statuses):
    _, done = fx.run(two_steps(cond), "cobol", {}, run_step=scripted({"J.A": first_rc}))
    assert [s.status for s in done.steps] == statuses


@pytest.mark.parametrize("status, shown", [(ExecStatus.infra_error, "incomplete"), (ExecStatus.timeout, "failed"),
                                           (ExecStatus.compile_error, "failed")])
def test_a_step_that_did_not_finish_blocks_dependents(status, shown):
    candidate, done = fx.run(fx.project_files(), "cobol", {}, run_step=scripted(status=status))
    assert [s.status for s in done.steps] == [status.value, "not_executed"]
    assert execution.run_status(candidate, done) == shown


@pytest.mark.parametrize("extra", [{}, {"output_files": {"NUMOUT": "1"}, "truncated": True}])
def test_a_missing_or_cut_output_is_not_passed_on(extra):
    candidate, done = fx.run(fx.project_files(), "cobol", {}, run_step=scripted(**extra))
    assert done.steps[1].status == "not_executed" and "DEMO.MID" not in done.final_datasets
    assert execution.run_status(candidate, done) == "failed"


@pytest.mark.parametrize("scenario", fx.SCENARIOS, ids=lambda s: s["name"])
def test_python_side_hands_datasets_between_jobs(scenario):
    candidate, done = fx.run(fx.project_files(), "python", fx.python_modules(), scenario["inputs"], fx.local_python)
    fx.check(done, scenario["expect"])
    assert done.candidate_sha256 == candidate.candidate_sha256


@pytest.mark.skipif(fx.BANK is None, reason="Connect's bank-batch sample is not in this checkout")
def test_connect_bank_sample_is_accepted_and_its_python_reference_matches_expected_outputs():
    candidate, done = fx.run(fx.bank_files(), "python", fx.BANK_PYTHON, run_step=fx.local_python)
    assert candidate.plan.job_order == ("DLYEXTR", "DLYINT", "DLYRPT")
    fx.check_bank(done)


def test_a_run_has_a_total_output_limit(monkeypatch):
    monkeypatch.setattr(execution, "MAX_RUN_CHARS", 10)
    _, done = fx.run(fx.project_files(), "python", fx.python_modules(), run_step=fx.local_python)
    last = done.steps[-1]
    assert last.truncated and last.outputs == {} and last.stdout == ""


def test_hostile_projects_are_refused_quickly():
    started = time.monotonic()
    refused(build(**{"manifest.json": manifest(lambda m: m.update(jobs=m["jobs"] * 2000))}), "at most")
    refused(graph.intake({"j.jcl": "//J JOB\n" + "//S EXEC PGM=P\n" * 20_000}), "too many")
    assert time.monotonic() - started < 20


@pytest.mark.parametrize("bindings", [{"../X": "a"}, {"IN": "../a"}, {"IN": "/etc/passwd"}])
def test_the_sandbox_refuses_unsafe_bindings(bindings):
    from app.executor import sandbox
    result = sandbox.run_case(Language.python, "print(1)", TestCase(id="t"), bindings=bindings,
                              runner=lambda *a, **k: pytest.fail("nothing may be started"))
    assert result.status == ExecStatus.infra_error and result.attempts == 0


# ----- routes -----

def import_project(client):
    project = client.post("/api/projects", json={"name": f"wf-{time.monotonic_ns()}"}).json()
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


def test_routes_run_candidates_and_preview_exactly_the_requested_one(client, monkeypatch):
    from app.executor import sandbox
    monkeypatch.setattr(sandbox, "run_case", fx.local_python)
    project = import_project(client)
    analysis = client.get(f"/api/projects/{project}/workflow").json()
    assert analysis["supported"] and analysis["input_datasets"] == ["DEMO.IN"], analysis["problems"]
    body = {"project_id": project, "side": "python"}
    broken = {**fx.python_modules(), "TOTAL": "raise ValueError('seeded defect')\n"}
    bad = finished(client, client.post("/api/workflow-runs", json={**body, "modules": broken}))
    assert bad["status"] == "failed" and bad["execution"]["steps"][1]["status"] == "abended"
    good = finished(client, client.post("/api/workflow-runs", json={**body, "modules": fx.python_modules()}))
    assert good["status"] == "completed" and good["execution"]["final_datasets"]["DEMO.OUT"] == "00030\n"
    assert good["progress"] == {"done": 2, "total": 2}
    preview = finished(client, client.post("/api/workflow-runs", json={
        **body, "candidate_run_id": good["id"], "datasets": {"DEMO.IN": "007\n"}}))
    assert preview["candidate_sha256"] == good["candidate_sha256"] != bad["candidate_sha256"]
    assert preview["execution"]["final_datasets"]["DEMO.OUT"] == "00007\n"
    whole = finished(client, client.post("/api/workflow-runs", json={**body, "candidate": good["candidate"]}))
    assert whole["candidate_sha256"] == good["candidate_sha256"]
    assert client.get(f"/api/workflow-runs/{bad['id']}").json() == bad  # history is not rewritten
    tampered = json.loads(json.dumps(good["candidate"]))
    tampered["modules"][0]["python_source"] += "#"
    response = client.post("/api/workflow-runs", json={**body, "candidate": tampered})
    assert response.json()["detail"]["code"] == "invalid_candidate", response.text
    other = import_project(client)
    response = client.post("/api/workflow-runs", json={"project_id": other, "side": "python",
                                                       "candidate_run_id": good["id"]})
    assert response.json()["detail"]["code"] == "candidate_not_found", response.text


@pytest.mark.parametrize("body, code", [
    ({"side": "python"}, "invalid_candidate"),
    ({"side": "python", "modules": {"FILTER": "pass"}}, "invalid_candidate"),
    ({"side": "cobol", "datasets": {"DEMO.EXTRA": "1"}}, "invalid_inputs"),
    ({"side": "python", "candidate_run_id": 999}, "candidate_not_found"),
])
def test_routes_refuse_bad_requests(client, body, code):
    project = import_project(client)
    response = client.post("/api/workflow-runs", json={"project_id": project, **body})
    assert response.json()["detail"]["code"] == code, response.text


@pytest.mark.parametrize("case", fx.SKIP_CASES)
def test_a_skip_blocks_only_the_steps_that_need_its_output(case):
    files, numbers, expected = fx.SKIP_CASES[case]
    fx.check_skips(fx.run(files(), "python", fx.python_modules(), {"DEMO.IN": numbers},
                          run_step=fx.local_python)[1], expected)
