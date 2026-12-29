"""Workflow Accept, Edit and Reject. Controlled: stand-in execution (labelled mock unless `real` is set, which
only relabels it) and scripted answers. Real Docker acceptance is in test_workflow_integration.py."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from app import db
from app.executor import sandbox
from app.schemas import ExecStatus
from tests import workflow_fixture as fx
from tests.test_workflow_lifecycle import DEFECT, INPUTS, code, model, repair, stand_in, start  # noqa: F401
from tests.test_workflows import finished, import_project


@pytest.fixture
def real(monkeypatch, stand_in):  # noqa: F811
    """Label the STAND-IN results as Docker, as conftest.docker_mode does: mock evidence cannot be accepted."""
    inner = sandbox.run_case
    monkeypatch.setattr(sandbox, "run_case",
                        lambda *a, **kw: inner(*a, **kw).model_copy(update={"execution_mode": "docker"}))


def state(client, run_id):
    response = client.get(f"/api/workflow-runs/{run_id}/review")
    assert response.status_code == 200, response.text
    return response.json()


def decide(client, run_id, decision="approve", sha=None, revision=None):
    found = state(client, run_id)
    body = {"reviewer": "tester", "decision": decision,
            "expected_candidate_sha256": sha or found["candidate_sha256"]}
    if revision is not False:
        body["expected_evidence_revision"] = revision or found["evidence_revision"]
    return client.post(f"/api/workflow-runs/{run_id}/reviews", json=body)


def codes(found):
    return {b["code"] for b in found["blockers"]}


def verify(client, project, run_id, name):
    return start(client, project, name, candidate_run_id=run_id)


def setup(client, modules=None):
    """A candidate run on the snapshot's own data (scenario preview), with its original run."""
    project = import_project(client)
    run = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": modules or fx.python_modules()}))
    original = finished(client, client.post("/api/workflow-runs", json={"project_id": project, "side": "cobol"}))
    return project, run, original


def test_accept_stale_edit_reject_and_history(client, real):
    project, run, _ = setup(client)
    found = state(client, run["id"])
    assert found["eligible"] and found["human_decision"] is None and not found["blockers"], found
    assert code(decide(client, run["id"], revision=False)) == (422, "evidence_revision_required")
    assert code(decide(client, run["id"], sha="0" * 64)) == (409, "stale_candidate")
    assert code(decide(client, run["id"], revision="0" * 64)) == (409, "stale_evidence")
    accepted = decide(client, run["id"])
    assert accepted.status_code == 201, accepted.text
    assert state(client, run["id"])["human_decision"] == "approve"

    # another input appears: the acceptance lapses and the candidate is blocked until it is run on it
    extra = start(client, project, "large", side="cobol")
    later = state(client, run["id"])
    assert later["human_decision"] is None and codes(later) == {"not_verified"}, later
    assert code(decide(client, run["id"])) == (409, "not_eligible")
    assert code(decide(client, run["id"], revision=found["evidence_revision"])) == (409, "stale_evidence")
    verify(client, project, run["id"], "large")
    assert state(client, run["id"])["eligible"] and extra

    source = run["modules"]["TOTAL"] + "# edited\n"
    body = {"editor": "tester", "modules": {"TOTAL": source}, "expected_candidate_sha256": run["candidate_sha256"]}
    url = f"/api/workflow-runs/{run['id']}/edit"
    assert code(client.post(url, json=body | {"expected_candidate_sha256": "0" * 64})) == (409, "stale_candidate")
    assert code(client.post(url, json=body | {"modules": {"TOTAL": run["modules"]["TOTAL"]}})) == (409, "no_change")
    assert code(client.post(url, json=body | {"modules": {"OTHER": "x"}})) == (422, "invalid_candidate")
    made = client.post(url, json=body).json()
    child = finished(client, SimpleNamespace(status_code=202, json=lambda: made, text=""))
    assert child["parent_run_id"] == run["id"] and child["candidate_sha256"] != run["candidate_sha256"]
    assert child["modules"]["FILTER"] == run["modules"]["FILTER"]
    assert client.get(f"/api/workflow-runs/{run['id']}").json() == run
    fresh = state(client, child["id"])
    assert fresh["human_decision"] is None and codes(fresh) == {"not_verified"} and not fresh["reviews"], fresh
    assert code(decide(client, child["id"])) == (409, "not_eligible")
    verify(client, project, child["id"], "large")
    assert state(client, child["id"])["eligible"]

    assert decide(client, run["id"]).status_code == 201
    assert decide(client, run["id"], "reject", revision=False).status_code == 201
    history = state(client, run["id"])
    assert history["human_decision"] == "reject"
    assert [r["decision"] for r in history["reviews"]] == ["approve", "edit", "approve", "reject"]
    for statement in ("DELETE FROM workflow_reviews", "UPDATE workflow_reviews SET decision = 'approve'"):
        with pytest.raises(sqlite3.IntegrityError), db.connect() as c:
            c.execute(statement)


def test_mismatch_and_missing_or_dropped_scenarios_block(client, real):
    project, bad, _ = setup(client, fx.python_modules() | {"TOTAL": DEFECT})
    start(client, project, "large", side="cobol")
    verify(client, project, bad["id"], "large")
    found = state(client, bad["id"])
    assert codes(found) == {"mismatch"} and code(decide(client, bad["id"])) == (409, "not_eligible")

    # submitting a corrected candidate afresh, with no parent, cannot drop the input that was already run
    good = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": fx.python_modules()}))
    assert codes(state(client, good["id"])) == {"not_verified"}
    verify(client, project, good["id"], "large")
    assert state(client, good["id"])["eligible"]


def test_declared_scenarios_are_required(client, real):
    project = client.post("/api/projects", json={"name": "declared"}).json()["id"]
    files = fx.project_files() | {"scenarios.json": json.dumps([{"id": "large", "datasets": {
        "DEMO.IN": INPUTS["large"]}}])}
    assert client.post(f"/api/projects/{project}/import", json={
        "files": [{"path": p, "content": c} for p, c in files.items()]}).status_code == 201
    run = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": fx.python_modules()}))
    finished(client, client.post("/api/workflow-runs", json={"project_id": project, "side": "cobol"}))
    found = state(client, run["id"])
    assert [(b["code"], b["scenario_id"]) for b in found["blockers"]] == [("not_verified", "large")], found


def imported(client, project, files):
    response = client.post(f"/api/projects/{project}/import",
                           json={"files": [{"path": p, "content": c} for p, c in files.items()]})
    assert response.status_code == 201, response.text


def submitted(client, project):
    run = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": fx.python_modules()}))
    finished(client, client.post("/api/workflow-runs", json={"project_id": project, "side": "cobol"}))
    return run


def test_a_new_snapshot_or_plan_cannot_drop_an_input(client, real):
    project, _, _ = setup(client)
    start(client, project, "large", side="cobol")
    shifted = fx.project_files()
    shifted["jcl/TOTAL.jcl"] = "//* moved down one line\n" + shifted["jcl/TOTAL.jcl"]  # another graph and plan hash
    imported(client, project, shifted)
    run = submitted(client, project)
    assert [(b["code"], b["scenario_id"]) for b in state(client, run["id"])["blockers"]] == [("not_verified", "large")]


@pytest.mark.parametrize("name, content", [
    ("Scenarios.JSON", [{"id": "large", "datasets": {"DEMO.IN": "040\n050\n"}}]),
    ("scenarios.json", [{"id": "large", "datasets": {"DEMO.TYPO": "040\n"}}]),
    ("scenarios.json", {}),
])
def test_declared_scenarios_never_fail_open(client, real, name, content):
    project = client.post("/api/projects", json={"name": "declared"}).json()["id"]
    imported(client, project, fx.project_files() | {name: json.dumps(content)})
    found = state(client, submitted(client, project)["id"])
    assert not found["eligible"] and codes(found) <= {"not_verified", "scenarios_unreadable"}, found


@pytest.mark.parametrize("status, blocker", [
    (ExecStatus.timeout, "execution_not_completed"), (ExecStatus.infra_error, "execution_not_completed"),
    (ExecStatus.runtime_error, "execution_not_completed")])
def test_unfinished_or_failed_execution_blocks(client, monkeypatch, real, status, blocker):
    inner = sandbox.run_case

    def failing(language, source, case, **kwargs):
        result = inner(language, source, case, **kwargs)
        if "# slow" in source:
            return result.model_copy(update={"status": status, "exit_code": 139, "output_files": {}})
        return result

    monkeypatch.setattr(sandbox, "run_case", failing)
    modules = {k: v + "# slow\n" for k, v in fx.python_modules().items()}
    _, run, _ = setup(client, modules)
    assert codes(state(client, run["id"])) == {blocker}
    assert code(decide(client, run["id"])) == (409, "not_eligible")


def test_mock_execution_is_not_accepted_but_can_be_rejected(client, stand_in):  # noqa: F811
    _, run, _ = setup(client)
    assert codes(state(client, run["id"])) == {"not_real_execution"}
    assert code(decide(client, run["id"])) == (409, "not_eligible")
    assert decide(client, run["id"], "reject").status_code == 201


def test_the_table_is_added_to_an_existing_database_and_twice_is_harmless(client):
    with db.connect() as c:
        c.executescript("DROP TABLE workflow_reviews")
    db.init_db()
    db.init_db()
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM workflow_reviews").fetchone()[0] == 0
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
