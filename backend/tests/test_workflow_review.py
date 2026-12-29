"""Workflow Accept, Edit and Reject. Controlled: stand-in execution (labelled mock unless `real` is set, which
only relabels it) and scripted answers. Real Docker acceptance is in test_workflow_integration.py."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from app import db
from app.executor import sandbox
from app.workflows import review
from app.schemas import ExecResult, ExecStatus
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


@pytest.mark.parametrize("renamed", [True, False])
def test_an_input_that_no_longer_maps_blocks(client, real, renamed):
    """An earlier run used other dataset names than the snapshot now reads: renamed, or one added without data."""
    project = client.post("/api/projects", json={"name": "renamed"}).json()["id"]
    imported(client, project, fx.project_files())
    start(client, project, "large", side="cobol")
    files = fx.project_files()
    if renamed:
        files = {path.replace("DEMO.IN", "DEMO.NEW"): text.replace("DEMO.IN", "DEMO.NEW")
                 for path, text in files.items()}
    else:  # FILTER also reads a second external dataset, for which the snapshot has no data
        files["jcl/FILTER.jcl"] = files["jcl/FILTER.jcl"].replace(
            "//SYSOUT", "//EXTRA DD DSN=DEMO.EXTRA,DISP=SHR\n//SYSOUT")
        manifest = json.loads(files["manifest.json"])
        manifest["jobs"][0]["steps"][0]["dd"].insert(1, {"name": "EXTRA", "dataset": "DEMO.EXTRA", "disp": "SHR"})
        manifest["datasets"].append({"name": "DEMO.EXTRA", "role": "input"})  # declared, with no data file
        files["manifest.json"] = json.dumps(manifest)
        files["cbl/FILTER.cbl"] = files["cbl/FILTER.cbl"].replace(
            "FILE-CONTROL.", "FILE-CONTROL.\n    SELECT EXT ASSIGN TO EXTRA ORGANIZATION IS LINE SEQUENTIAL.").replace(
            "FILE SECTION.", "FILE SECTION.\nFD EXT.\n01 EXT-REC PIC X(3).")
    imported(client, project, files)
    name = "DEMO.NEW" if renamed else "DEMO.IN"
    datasets = {name: INPUTS["small"]} | ({} if renamed else {"DEMO.EXTRA": "001\n"})
    modules = fx.python_modules()
    modules["FILTER"] += "" if renamed else 'os.environ.get("DD_EXTRA", "EXTRA")\n'
    run = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": modules, "datasets": datasets}))
    finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "cobol", "datasets": datasets}))
    found = state(client, run["id"])
    assert not found["eligible"] and "earlier_input_not_covered" in codes(found), found
    assert code(decide(client, run["id"])) == (409, "not_eligible")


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


# ----- absent input -----------------------------------------------------------------------------

LENIENT = """import os, sys
if not os.path.exists("TXNIN"):
    print("BAD RECORDS 000")
    sys.exit(0)
"""
TXN = "DEMO.VAL.TXN"
needs_conditional = pytest.mark.skipif(fx.CONDITIONAL is None,
                                       reason="Connect's conditional sample is not in this checkout")


def missing_input_is_an_abend(monkeypatch, python_change=None):
    """The COBOL side is a STAND-IN (GnuCOBOL's real behaviour is in test_workflows_docker.py). The Python
    side really runs, and without its input file really fails to open it."""
    def local(language, source, case):
        if language == "cobol":
            program = "TXNVAL" if "TXNVAL" in source else "TXNTOT"
            if "TXNIN" not in case.files:
                return ExecResult(test_case_id=case.id, status=ExecStatus.runtime_error, exit_code=1,
                                  stderr="libcob: x: error: file does not exist", execution_mode="mock")
            return fx.local_python("python", fx.CONDITIONAL_PYTHON[program], case)
        result = fx.local_python(language, source, case)
        return result.model_copy(update=python_change or {}) if "TXNIN" not in case.files else result

    def run_case(language, source, case, **kwargs):  # relabelled as `real` does, so the gate is reached
        return local(language, source, case).model_copy(update={"execution_mode": "docker"})

    monkeypatch.setattr(sandbox, "run_case", run_case)


def conditional(client, modules):
    project = client.post("/api/projects", json={"name": "conditional"}).json()["id"]
    imported(client, project, fx.conditional_files())
    run = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": modules}))
    return project, run


def absent_run(client, project, side, name=TXN, **body):
    return finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": side, "scenario_id": "no-input", "absent_datasets": [name], **body}))


def verify_normal(client, project, run_id):
    for wanted in state(client, run_id)["required_scenarios"]:
        if not wanted["absent"]:
            body = {"project_id": project, "datasets": wanted["datasets"], "scenario_id": wanted["scenario_id"]}
            finished(client, client.post("/api/workflow-runs", json=body | {"side": "cobol"}))
            finished(client, client.post("/api/workflow-runs",
                                         json=body | {"side": "python", "candidate_run_id": run_id}))


@needs_conditional
@pytest.mark.parametrize("change, blocker", [
    ({"exit_code": 2}, "missing_input_discrepancy"),
    ({"stdout": "carried on\n"}, "missing_input_discrepancy"),
    ({"status": ExecStatus.ok, "exit_code": 0}, "missing_input_discrepancy"),   # downstream then runs
    ({"status": ExecStatus.timeout, "exit_code": None}, "missing_input_unproven"),
    ({"truncated": True}, "missing_input_unproven"),
    ({"status": ExecStatus.infra_error, "exit_code": None}, "execution_not_completed"),
])
def test_a_different_or_incomplete_failure_stays_blocked(client, monkeypatch, real, change, blocker):
    missing_input_is_an_abend(monkeypatch, change)
    project, run = conditional(client, fx.CONDITIONAL_PYTHON)
    verify_normal(client, project, run["id"])
    absent_run(client, project, "cobol")
    absent_run(client, project, "python", candidate_run_id=run["id"])
    found = state(client, run["id"])
    assert codes(found) == {blocker} and not found["eligible"], found
    assert code(decide(client, run["id"])) == (409, "not_eligible")


@needs_conditional
def test_lenient_python_is_blocked_repaired_and_verified_again(client, monkeypatch, real):
    missing_input_is_an_abend(monkeypatch)
    modules = fx.CONDITIONAL_PYTHON
    project, broken = conditional(client, modules | {"TXNVAL": LENIENT + modules["TXNVAL"]})
    verify_normal(client, project, broken["id"])
    before = state(client, broken["id"])
    assert codes(before) == {"not_verified"} and not before["eligible"], before
    original = absent_run(client, project, "cobol")
    modern = absent_run(client, project, "python", candidate_run_id=broken["id"])
    verify_normal(client, project, broken["id"])                 # normal-input success does not clear it
    found = state(client, broken["id"])
    assert codes(found) == {"missing_input_discrepancy"}, found
    assert code(decide(client, broken["id"])) == (409, "not_eligible")
    assert code(decide(client, broken["id"], revision=before["evidence_revision"])) == (409, "stale_evidence")

    model(monkeypatch, modules["TXNVAL"])                        # a SCRIPTED answer, not Gemini
    made = repair(client, modern, original)
    assert made.status_code == 201, made.text
    sent = made.json()["evidence"]
    assert sent["absent_inputs"] == ["TXNIN"] and sent["expected"]["status"] == "abended"
    assert sent["expected"]["return_code"] == 1 and "libcob" in sent["expected"]["stderr"]
    child = finished(client, SimpleNamespace(status_code=202, json=made.json, text=""))
    assert child["modules"] == modules and child["candidate_sha256"] != broken["candidate_sha256"]
    assert code(decide(client, child["id"])) == (409, "not_eligible")   # normal inputs not yet verified
    verify_normal(client, project, child["id"])
    fixed = state(client, child["id"])
    assert fixed["eligible"], fixed
    assert decide(client, child["id"]).status_code == 201


def test_a_missing_file_is_not_an_empty_file(client, real):
    project, run, _ = setup(client)
    empty = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "cobol", "datasets": {"DEMO.IN": ""}}))
    absent = absent_run(client, project, "cobol", name="DEMO.IN")
    assert empty["scenario_sha256"] != absent["scenario_sha256"] and "absent" not in empty["scenario"]
    assert len({s["input_sha256"] for s in state(client, run["id"])["required_scenarios"]}) == 3
    response = client.post("/api/workflow-runs", json={"project_id": project, "side": "cobol",
                                                       "datasets": {"DEMO.IN": "1"}, "absent_datasets": ["DEMO.IN"]})
    assert code(response) == (422, "invalid_inputs")


def test_a_declared_or_known_absent_input_cannot_be_left_out(client, monkeypatch, real):
    project = client.post("/api/projects", json={"name": "declared-absent"}).json()["id"]
    imported(client, project, fx.project_files() | {
        "scenarios.json": json.dumps([{"id": "no-input", "datasets": {}, "absent": ["DEMO.IN"]}])})
    found = state(client, submitted(client, project)["id"])
    assert [(b["code"], b["scenario_id"]) for b in found["blockers"]] == [("not_verified", "no-input")], found

    monkeypatch.setattr(review, "KNOWN_ABSENT", {("FILTER", "NUMIN")})
    _, run, _ = setup(client)
    found = state(client, run["id"])
    assert [(b["code"], b["scenario_id"]) for b in found["blockers"]] == [("not_verified", "absent-DEMO.IN")], found
    assert code(decide(client, run["id"])) == (409, "not_eligible")


@pytest.mark.skipif(fx.CONDITIONAL is None, reason="Connect's conditional sample is not in this checkout")
def test_conditional_batch_requires_the_missing_input_without_any_declaration(client, real):
    project = client.post("/api/projects", json={"name": "conditional"}).json()["id"]
    imported(client, project, fx.conditional_files())
    run = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "modules": fx.CONDITIONAL_PYTHON}))
    finished(client, client.post("/api/workflow-runs", json={"project_id": project, "side": "cobol"}))
    found = state(client, run["id"])
    assert not found["eligible"]
    assert ("not_verified", "absent-DEMO.VAL.TXN") in [(b["code"], b.get("scenario_id")) for b in found["blockers"]]
