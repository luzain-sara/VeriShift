"""Deployment, remote runs and jobs through the real Zowe SDK against a stand-in z/OSMF.

Nothing here reaches a mainframe and no job executes: the stand-in "writes" the stdout each test chooses.
The sandbox is faked too, so tests that need deployable evidence state that they pretend it was real."""
import json
import os
import subprocess

import pytest

from app import db, deployments, provenance
from app.pipeline.contracts import Budget
from app.projects import zosmf
from app.reports import ComparisonPolicy
from app.executor import sandbox
from tests.conftest import approval as review_body
from app.schemas import ExecuteRequest, TestCase
from tests.pipeline.test_core_integration import SyntheticLoanRuntime
from tests.test_pipeline_runtime import CASES, COBOL, api, create, gemini, wait  # noqa: F401  (fixtures)
from tests.test_v2_contract import Recorder
from tests.test_v2_governance import BAD, GOOD, sha
from tests.test_zowe_adapter import ADAPTER, NODE, TOKEN, code, configure

COBOL_STDOUT = SyntheticLoanRuntime(30)(ExecuteRequest(
    language="cobol", source=COBOL, test_cases=[TestCase(**CASES[0])]), budget=Budget()).results[0].stdout
REAL_SUMMARY = deployments.execution_summary
REAL_RESOLVE = sandbox._resolve
# approval needs docker-labelled evidence; the runner behind it is still the fake
pytestmark = pytest.mark.usefixtures("docker_mode")


@pytest.fixture
def mainframe(monkeypatch):
    """mainframe(FAKE_STDOUT=..., FAKE_CORRUPT=...) starts the stand-in with the adapter."""
    if not NODE or not (ADAPTER / "node_modules" / "@zowe" / "zos-jobs-for-zowe-sdk").is_dir():
        pytest.skip("Node or zowe-adapter/node_modules is missing")
    started = []

    def start(**env):
        process = subprocess.Popen([NODE, "test/stack.js"], cwd=ADAPTER, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, text=True,
                                   env=os.environ | {"ZOWE_ADAPTER_TOKEN": TOKEN} | env)
        started.append(process)
        configure(monkeypatch, int(process.stdout.readline()))

    yield start
    for process in started:
        process.kill()
        process.wait(10)


def pretend_real(monkeypatch):
    """The test double ran "docker", so its evidence says mock. State that it was real, for the gate only."""
    monkeypatch.setattr(deployments, "execution_summary",
                        lambda run: REAL_SUMMARY(run) | {"status": "real_sandbox", "coverage": "complete"})


def verified(api, source=GOOD, approve=True) -> tuple[int, str]:
    rid = wait(api, create(api, python_source=source)["id"])["id"]
    current = sha(api, rid)
    if approve:
        reviewed = api.post(f"/api/runs/{rid}/reviews", json=review_body(api, rid))
        assert reviewed.is_success, reviewed.text
    return rid, current


def plan(api, rid, current):
    return api.post(f"/api/runs/{rid}/deployments",
                    json={"expected_candidate_sha256": current, "requested_by": "dev"})


def approval(current):
    return {"approver": "lead", "expected_candidate_sha256": current, "confirm": True}


def test_the_whole_round_trip(api, monkeypatch, mainframe):
    mainframe(FAKE_STDOUT=COBOL_STDOUT)
    rid, current = verified(api)
    pretend_real(monkeypatch)
    call = Recorder(api)
    assert call("get", "/api/mainframe/capabilities")["deploy"] is True

    planned = call("post", "/api/runs/{run_id}/deployments",
                   {"expected_candidate_sha256": current, "requested_by": "dev"}, run_id=rid, expect=201)
    assert planned["status"] == "planned" and planned["directory"] is None
    assert call("get", "/api/mainframe/uss")["entries"] == []  # nothing was uploaded by planning

    one, did = "/api/deployments/{deployment_id}", planned["id"]
    done = call("post", one + "/approve", approval(current), deployment_id=did)
    assert done["status"] == "deployed" and done["approved_by"] == "lead" and done["current"] is True
    assert done["files"] == [{"name": "candidate.py", "sha256": current, "size": len(GOOD.encode())}]
    assert done["integrity"]["result"] == "match" and done["directory"].startswith("/u/veri/d")
    assert [e["type"] for e in call("get", "/api/mainframe/uss")["entries"]] == ["directory"]
    again = api.post(f"/api/deployments/{did}/approve", json=approval(current))
    assert code(again) == "deployment_not_planned"

    call("post", one + "/verify", deployment_id=did)
    call("get", one, deployment_id=did)
    assert len(call("get", "/api/runs/{run_id}/deployments", run_id=rid)) == 1

    job = call("post", one + "/executions", {"test_case_id": CASES[0]["id"], "requested_by": "dev", "confirm": True},
               deployment_id=did, expect=201)
    assert job["status"] == "submitted" and job["jobid"].startswith("JOB") and job["parity"] is None
    ended = call("post", "/api/mainframe/jobs/{job_id}/refresh", job_id=job["id"])
    assert ended["status"] == "finished" and ended["retcode"] == "CC 0000" and ended["spool"]
    assert ended["parity"]["verdict"] == "match" and ended["parity"]["diffs"] == []
    call("get", "/api/mainframe/jobs/{job_id}", job_id=job["id"])

    member = call("post", "/api/mainframe/jobs",
                  {"member": "ibmuser.demo.jcl(runcbl)", "requested_by": "dev", "confirm": True}, expect=201)
    assert member["kind"] == "jcl_member" and member["jobname"] == "MEMBERJB"
    assert call("post", "/api/mainframe/jobs/{job_id}/refresh", job_id=member["id"])["parity"] is None
    assert len(call("get", "/api/mainframe/jobs")) == 2


def test_different_remote_output_is_a_mismatch(api, monkeypatch, mainframe):
    mainframe(FAKE_STDOUT=COBOL_STDOUT.replace("0", "1", 1))
    rid, current = verified(api)
    pretend_real(monkeypatch)
    did = plan(api, rid, current).json()["id"]
    api.post(f"/api/deployments/{did}/approve", json=approval(current))
    job = api.post(f"/api/deployments/{did}/executions",
                   json={"test_case_id": CASES[0]["id"], "requested_by": "d", "confirm": True}).json()
    parity = api.post(f"/api/mainframe/jobs/{job['id']}/refresh").json()["parity"]
    assert parity["verdict"] == "mismatch" and parity["diffs"][0]["channel"] == "stdout"


def test_a_file_that_reads_back_differently_is_not_deployed(api, monkeypatch, mainframe):
    mainframe(FAKE_CORRUPT="1")
    rid, current = verified(api)
    pretend_real(monkeypatch)
    did = plan(api, rid, current).json()["id"]
    record = api.post(f"/api/deployments/{did}/approve", json=approval(current)).json()
    assert record["status"] == "integrity_failed" and record["integrity"]["result"] == "mismatch"
    run = api.post(f"/api/deployments/{did}/executions",
                   json={"test_case_id": CASES[0]["id"], "requested_by": "d", "confirm": True})
    assert code(run) == "integrity_failed"
    assert api.get("/api/mainframe/jobs").json() == []


def test_mock_evidence_and_unapproved_or_failing_candidates_are_refused(api, monkeypatch, mainframe):
    mainframe()
    docker_labelled = sandbox._resolve
    monkeypatch.setattr(sandbox, "_resolve", REAL_RESOLVE)
    rid, current = verified(api, approve=False)
    refused = plan(api, rid, current)
    assert code(refused) == "not_deployable"
    assert "the evidence is not from real sandbox execution" in refused.json()["detail"]["reasons"]
    monkeypatch.setattr(sandbox, "_resolve", docker_labelled)
    pretend_real(monkeypatch)
    unapproved, other = verified(api, approve=False)
    assert "no current human approval of this candidate" in plan(api, unapproved, other).json()["detail"]["reasons"]
    failing, bad = verified(api, source=BAD, approve=False)
    assert code(plan(api, failing, bad)) == "not_deployable"
    assert code(plan(api, rid, "0" * 64)) == "stale_candidate"
    assert api.get("/api/mainframe/uss").json()["entries"] == []


def test_approval_must_be_explicit_and_a_changed_candidate_voids_the_plan(api, monkeypatch, mainframe):
    mainframe()
    rid, current = verified(api)
    pretend_real(monkeypatch)
    did = plan(api, rid, current).json()["id"]
    for body in ({"approver": "lead", "expected_candidate_sha256": current},
                 approval(current) | {"confirm": False}, approval(current) | {"approver": "  "}):
        assert api.post(f"/api/deployments/{did}/approve", json=body).status_code == 422
    api.post(f"/api/runs/{rid}/candidate", json={"python_source": GOOD + "# edited\n", "editor": "e"})
    wait(api, rid)
    assert code(api.post(f"/api/deployments/{did}/approve", json=approval(current))) == "stale_candidate"
    record = api.get(f"/api/deployments/{did}").json()
    assert record["status"] == "planned" and record["current"] is False
    assert api.get("/api/mainframe/uss").json()["entries"] == []


def test_paths_and_members_outside_the_allowlists_are_refused(api, mainframe):
    mainframe()
    assert code(api.get("/api/mainframe/uss", params={"path": "/etc"})) == "path_not_allowed"
    refused = api.post("/api/mainframe/jobs",
                       json={"member": "SYS1.PROCLIB(IEFBR14)", "requested_by": "d", "confirm": True})
    assert code(refused) == "jcl_not_allowed" and api.get("/api/mainframe/jobs").json() == []
    assert code(api.get("/api/deployments/999")) == "deployment_not_found"
    assert code(api.get("/api/mainframe/jobs/999")) == "job_not_found"


def test_the_direct_connector_never_writes(api):
    assert api.get("/api/mainframe/capabilities").json()["deploy"] is False
    response = api.post("/api/mainframe/jobs",
                        json={"member": "A.B(C)", "requested_by": "d", "confirm": True})
    assert code(response) == "mainframe_not_configured"


def test_only_the_copybooks_a_program_copies_are_imported(api, mainframe):
    mainframe()
    project = api.post("/api/projects", json={"name": "z"}).json()["id"]
    body = {"resolve_copybooks": True, "sources": [{"dataset": "IBMUSER.DEMO.CBL"},
                                                   {"dataset": "IBMUSER.DEMO.CPY", "kind": "copybook"}]}
    imported = api.post(f"/api/projects/{project}/import-zosmf", json=body)
    assert imported.status_code == 201
    assert [f["path"] for f in imported.json()["files"]] == ["IBMUSER.DEMO.CBL/MAIN.cbl", "IBMUSER.DEMO.CPY/CALC.cpy"]
    body["sources"][1]["members"] = []
    missing = api.post(f"/api/projects/{project}/import-zosmf", json=body)
    assert code(missing) == "invalid_import" and "CALC" in missing.text


def test_a_later_rejection_voids_the_plan(api, monkeypatch, mainframe):
    mainframe()
    rid, current = verified(api)
    pretend_real(monkeypatch)
    did = plan(api, rid, current).json()["id"]
    api.post(f"/api/runs/{rid}/reviews", json={"reviewer": "r", "decision": "reject",
                                               "expected_candidate_sha256": current})
    assert code(api.post(f"/api/deployments/{did}/approve", json=approval(current))) == "not_deployable"
    assert api.get("/api/mainframe/uss").json()["entries"] == []


def test_a_failed_transfer_is_recorded_and_never_retried(api, monkeypatch, mainframe):
    mainframe()
    rid, current = verified(api)
    pretend_real(monkeypatch)
    did = plan(api, rid, current).json()["id"]

    def broken(*_):
        raise zosmf.MainframeError(504, "mainframe_timeout", "no answer")
    monkeypatch.setattr(deployments.zowe, "uss_create", broken)
    assert code(api.post(f"/api/deployments/{did}/approve", json=approval(current))) == "mainframe_timeout"
    record = api.get(f"/api/deployments/{did}").json()
    assert (record["status"], record["error_code"]) == ("failed", "mainframe_timeout")
    assert record["environment"] == "stand-in"
    assert code(api.post(f"/api/deployments/{did}/approve", json=approval(current))) == "deployment_not_planned"


def test_an_interrupted_upload_is_failed_at_the_next_start(api, monkeypatch, mainframe):
    mainframe()
    rid, current = verified(api)
    pretend_real(monkeypatch)
    did = plan(api, rid, current).json()["id"]
    deployments._update("deployments", did, status="deploying")
    db.init_db()
    record = api.get(f"/api/deployments/{did}").json()
    assert (record["status"], record["error_code"]) == ("failed", "interrupted")


@pytest.mark.parametrize("encoded", ["TOTAL|1.00\n".encode("cp037"), b"TOTAL|1.00\r\n", "TOTAL|1.00\n".encode("utf-16")])
def test_output_in_another_encoding_is_never_a_match(monkeypatch, encoded):
    """Fixture bytes, not z/OS: EBCDIC, CRLF and UTF-16 output must not pass as the recorded UTF-8."""
    monkeypatch.setattr(deployments.zowe, "uss_file",
                        lambda connection, path: encoded if path.endswith("stdout.txt") else b"")
    expected = {"stdout": "TOTAL|1.00\n", "stderr": "", "output_files": {}, "outputs": [],
                "policy": ComparisonPolicy().model_dump(mode="json")}
    verdict = deployments._parity(None, "/u/veri/x", expected, "CC 0000")["verdict"]
    assert verdict == "mismatch"


def test_utf8_text_outside_ascii_is_uploaded_byte_for_byte(api, monkeypatch, mainframe):
    mainframe()
    source = GOOD + "# caf\u00e9 \u20b9 [ ] | ^\n"
    rid, current = verified(api, source=source)
    pretend_real(monkeypatch)
    did = plan(api, rid, current).json()["id"]
    record = api.post(f"/api/deployments/{did}/approve", json=approval(current)).json()
    assert record["status"] == "deployed" and record["files"][0]["size"] == len(source.encode("utf-8"))
    assert record["files"][0]["sha256"] == current


# ---------- approval, re-verification and deployment together ----------

def state_of(api, rid):
    return api.get(f"/api/runs/{rid}/evidence").json()["acceptance"]


def review(api, rid, body):
    return api.post(f"/api/runs/{rid}/reviews", json=body)


def test_a_defective_candidate_cannot_be_approved_or_deployed(api, mainframe):
    mainframe()
    rid, current = verified(api, BAD, approve=False)
    assert review(api, rid, review_body(api, rid)).status_code == 409
    assert state_of(api, rid) == {"verification_state": "failed", "human_decision": None,
                                  "verified_acceptance": False}
    assert code(plan(api, rid, current)) == "not_deployable"


def test_mock_evidence_cannot_be_approved(api, monkeypatch):
    monkeypatch.setattr(sandbox, "_resolve", REAL_RESOLVE)
    rid, _ = verified(api, approve=False)
    refused = review(api, rid, review_body(api, rid))
    assert refused.status_code == 409 and "real sandbox execution is required" in refused.json()["detail"]
    assert state_of(api, rid)["verification_state"] == "mock"


def test_reverification_needs_a_new_approval_and_the_new_one_deploys(api, mainframe):
    mainframe()
    rid, current = verified(api, approve=False)
    body = review_body(api, rid)
    missing = {k: v for k, v in body.items() if k != "expected_evidence_revision"}
    assert review(api, rid, missing).status_code == 422
    assert review(api, rid, body).status_code == 201
    assert state_of(api, rid)["verified_acceptance"] is True
    old_plan = plan(api, rid, current).json()["id"]

    assert api.post(f"/api/runs/{rid}/reverify", json={"expected_candidate_sha256": current}).status_code == 202
    wait(api, rid)
    assert state_of(api, rid)["verified_acceptance"] is False
    assert review(api, rid, body).status_code == 409  # the old evidence revision
    assert code(plan(api, rid, current)) == "not_deployable"
    assert api.post(f"/api/deployments/{old_plan}/approve", json=approval(current)).status_code == 409

    fresh = review_body(api, rid)
    assert fresh["expected_evidence_revision"] != body["expected_evidence_revision"]
    assert review(api, rid, fresh).status_code == 201
    did = plan(api, rid, current).json()["id"]
    done = api.post(f"/api/deployments/{did}/approve", json=approval(current)).json()
    assert done["status"] == "deployed" and done["files"][0]["sha256"] == current

    api.post(f"/api/runs/{rid}/candidate", json={"python_source": GOOD + "\n", "editor": "dev"})
    wait(api, rid)
    assert state_of(api, rid)["verified_acceptance"] is False
    assert review(api, rid, fresh).status_code == 409
    assert code(plan(api, rid, current)) == "stale_candidate"


def test_tampered_evidence_is_unattested_and_cannot_be_approved_again(api, mainframe):
    mainframe()
    rid, current = verified(api)
    assert state_of(api, rid)["verified_acceptance"] is True
    with db.connect() as c:
        evidence = json.loads(c.execute("SELECT evidence FROM runs WHERE id = ?", (rid,)).fetchone()[0])
        evidence["limitations"].append("a later revision of the evidence")
        c.execute("UPDATE runs SET evidence = ? WHERE id = ?", (json.dumps(evidence), rid))
    stale = state_of(api, rid)
    assert stale["human_decision"] is None and stale["verified_acceptance"] is False
    assert stale["verification_state"] == "unattested"  # changed outside the pipeline, not merely "unavailable"
    again = review(api, rid, review_body(api, rid))
    assert again.status_code == 409 and "not produced by this server" in again.json()["detail"]
    assert code(plan(api, rid, current)) == "not_deployable"
