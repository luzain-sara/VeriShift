"""Approval needs execution evidence this server produced, for exactly what is being approved.
Docker is MOCKED. `docker_mode` only makes the fake report itself as Docker so that eligible
evidence can be produced; test_docker_integration.py covers the real thing."""
import subprocess
import threading

import pytest

from app import db, governance
from app.executor import sandbox
from app.pipeline import orchestration
from app.pipeline_runtime.store import SqliteRunStore
from app.routers import runs
from app.pipeline.review import SUITE_BINDING
from app.pipeline.review import test_suite_sha256 as suite_sha256
from app.pipeline.verification import report_from_results
from app.reports import ComparisonPolicy, EvidenceReport
from app.schemas import ExecResult, TestCase
from tests.test_pipeline_runtime import CASES, RULE, api, create, gemini, wait  # noqa: F401 - fixtures
from tests.pipeline.test_core_integration import candidate_source
from app.governance import sha as sha256
from tests.conftest import approval
from tests.test_v2_security import fake_repairer



def forged(rid, cobol, python, hashes):
    """Evidence no program produced, consistent in every way a client can make it."""
    cases = [TestCase(id="T")]
    fake = ExecResult(test_case_id="T", status="ok", exit_code=0, stdout="trust me\n", execution_mode="docker",
                      undecoded_sha256=hashes)
    verification = report_from_results(cobol, python, cases, cobol_results=[fake], python_results=[fake],
                                       policy=ComparisonPolicy())
    evidence = EvidenceReport(run_id=rid, execution_mode="docker", candidate_sha256=sha256(python),
                              verification=verification,
                              limitations=[SUITE_BINDING + suite_sha256(cases)])
    return [c.model_dump(mode="json") for c in cases], evidence.model_dump(mode="json")


@pytest.mark.parametrize("hashes", [{}, {"stdout": "0" * 64}, None], ids=["clean", "invented", "absent"])
def test_client_supplied_evidence_cannot_be_approved(client, hashes):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X",
                                         "python_source": "print(1)\n"}).json()["id"]
    cases, evidence = forged(rid, "X", "print(1)\n", hashes)
    client.patch(f"/api/runs/{rid}", json={"status": "running", "test_cases": cases, "evidence": evidence,
                                           "verification": evidence["verification"]})
    patched = client.patch(f"/api/runs/{rid}", json={"status": "completed", "evidence_seal": "0" * 64})
    assert patched.status_code == 200 and "evidence_seal" not in patched.json()
    response = client.post(f"/api/runs/{rid}/reviews", json=approval(client, rid))
    assert response.status_code == 409 and "not produced by this server" in response.json()["detail"]
    assert "does not carry this server's verification seal" in client.get(f"/api/runs/{rid}/export").json()["notice"]


def test_mock_evidence_cannot_be_approved(api):
    run = wait(api, create(api)["id"])
    assert run["evidence"]["execution_mode"] == "mock"
    response = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert response.status_code == 409 and "simulated or mocked" in response.json()["detail"]


def test_behavioral_mismatch_cannot_be_approved(api, docker_mode):
    run = wait(api, create(api, python_source=candidate_source(90), business_rules=[RULE])["id"])
    run_is_wrong = run["evidence"]["verification"]["mismatched"]
    response = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert response.status_code == 409 and "Not every test case matched" in response.json()["detail"]
    assert run_is_wrong == 1
    execution = api.get(f"/api/runs/{run['id']}/evidence").json()["execution"]  # still visible
    assert execution["status"] == "real_sandbox" and execution["failing_cases"]


# ---------- legitimate approval, and what ends it ----------

def approve(api, rid, **extra):
    return api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid, **extra))


def export(api, rid):
    return api.get(f"/api/runs/{rid}/export").json()


@pytest.fixture
def verified(api, docker_mode, settled):
    """A run the pipeline verified: every case matched, under a (faked) real sandbox."""
    run = wait(api, create(api)["id"])
    assert run["status"] == "completed"
    settled()
    return run


def test_pipeline_evidence_can_be_approved_and_the_seal_stays_private(api, verified):
    rid = verified["id"]
    assert approve(api, rid, expected_candidate_sha256=sha256(verified["python_source"])).status_code == 201
    document = export(api, rid)
    assert document["latest_human_decision"] == "approve" and "seal" not in (document["notice"] or "")
    for body in (verified, document["run"], api.get("/api/runs").json()[0], *document["reviews"]):
        assert "evidence_seal" not in body


def test_surviving_mutants_alone_do_not_block(api, verified):
    assert verified["evidence"]["mutation"]["survived"] > 0
    assert approve(api, verified["id"]).status_code == 201


@pytest.mark.parametrize("patch", [
    lambda run: {"evidence": run["evidence"]},
    lambda run: {"verification": run["verification"]},
    lambda run: {"status": "running"},
    lambda run: {"mutation": None},
], ids=["same-evidence", "same-verification", "status", "mutation-removed"])
def test_any_overwrite_ends_the_approval_but_keeps_the_history(api, verified, patch):
    rid = verified["id"]
    assert approve(api, rid).status_code == 201
    assert api.patch(f"/api/runs/{rid}", json=patch(verified)).status_code == 200
    document = export(api, rid)
    assert document["latest_human_decision"] is None
    assert [r["decision"] for r in document["reviews"]] == ["approve", "needs_changes"]
    assert document["reviews"][-1]["target"] == "system:inputs-changed"
    assert approve(api, rid).status_code == 409


def test_a_failed_run_cannot_be_flipped_to_completed(api, docker_mode, settled, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("after a fully matching baseline")

    monkeypatch.setattr(orchestration, "mutate", broken)
    run = wait(api, create(api)["id"])
    assert run["status"] == "failed" and run["evidence"]["verification"]["matched"] == len(CASES)
    settled()
    for status in ("running", "completed"):
        assert api.patch(f"/api/runs/{run['id']}", json={"status": status}).status_code == 200
    assert approve(api, run["id"]).status_code == 409


def test_old_evidence_cannot_be_replayed_after_editing_away_and_back(api, verified, settled):
    rid, original = verified["id"], verified["python_source"]
    assert approve(api, rid).status_code == 201
    api.post(f"/api/runs/{rid}/candidate", json={"python_source": "other = 1\n", "editor": "e"})
    wait(api, rid)
    settled()
    assert export(api, rid)["latest_human_decision"] != "approve"
    assert approve(api, rid, expected_candidate_sha256=sha256(original)).status_code == 409
    api.patch(f"/api/runs/{rid}", json={"status": "running", "python_source": original,
                                        "evidence": verified["evidence"]})
    api.patch(f"/api/runs/{rid}", json={"status": "completed"})
    assert approve(api, rid).status_code == 409
    assert export(api, rid)["latest_human_decision"] != "approve"


def test_a_candidate_defect_found_by_a_generated_test_blocks(api, docker_mode, monkeypatch):
    real = orchestration.mutate

    def with_defect(*args, **kwargs):
        found = real(*args, **kwargs)
        note = "candidate_defect:G-1: actual candidate differs from COBOL"
        return found.model_copy(update={"unresolved": (*found.unresolved, note)})

    monkeypatch.setattr(orchestration, "mutate", with_defect)
    run = wait(api, create(api)["id"])
    verification = run["evidence"]["verification"]
    assert run["status"] == "completed" and verification["matched"] == verification["total"]
    response = approve(api, run["id"])
    assert response.status_code == 409 and "generated test" in response.json()["detail"]


def test_an_unsealed_run_is_approvable_once_reverified(api, verified):
    rid = verified["id"]
    with db.connect() as c:  # as stored before evidence was sealed
        c.execute("UPDATE runs SET evidence_seal = NULL WHERE id = ?", (rid,))
    assert approve(api, rid).status_code == 409
    api.post(f"/api/runs/{rid}/candidate", json={"python_source": verified["python_source"], "editor": "e"})
    wait(api, rid)
    assert approve(api, rid).status_code == 201


def test_upgrading_marks_earlier_approvals_as_no_longer_current(client):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X"}).json()["id"]
    with db.connect() as c:
        governance.add_review(c, rid, "asha", "approve", "", None)
        c.execute("ALTER TABLE runs DROP COLUMN evidence_seal")  # a database from before the column
    db.init_db()
    db.init_db()  # marked once only
    history = client.get(f"/api/runs/{rid}/reviews").json()
    assert [(r["decision"], r["target"]) for r in history] == [
        ("approve", None), ("needs_changes", "system:inputs-changed")]


# ---------- approval against a concurrent candidate edit ----------

def held(monkeypatch, module, name):
    """Make module.name stop, holding the database write lock, until released."""
    entered, release, real = threading.Event(), threading.Event(), getattr(module, name)

    def paused(*args, **kwargs):
        monkeypatch.setattr(module, name, real)  # only the first caller waits
        entered.set()
        assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, paused)
    return entered, release


def in_thread(call):
    done = []
    thread = threading.Thread(target=lambda: done.append(call()))
    thread.start()
    return thread, done


def edit(api, rid):
    return api.post(f"/api/runs/{rid}/candidate", json={"python_source": "other = 1\n", "editor": "e"})


def test_an_edit_waits_for_an_approval_in_progress_and_then_retires_it(api, verified, monkeypatch):
    rid = verified["id"]
    body = approval(api, rid)  # read first: reading a run also asks for its blockers, and must not be the call held
    entered, release = held(monkeypatch, governance, "approval_blockers")
    approving, approved = in_thread(lambda: api.post(f"/api/runs/{rid}/reviews", json=body))
    assert entered.wait(10)
    editing, edited = in_thread(lambda: edit(api, rid))
    editing.join(0.5)
    assert editing.is_alive()  # blocked behind the approval's transaction
    release.set()
    approving.join(10), editing.join(10)
    assert (approved[0].status_code, edited[0].status_code) == (201, 200)
    assert approved[0].json()["candidate_sha256"] == sha256(verified["python_source"])
    wait(api, rid)
    assert export(api, rid)["latest_human_decision"] != "approve"


@pytest.mark.parametrize("expect", [True, False], ids=["with-expected-sha", "without"])
def test_an_approval_waits_for_an_edit_in_progress_and_is_then_refused(api, verified, monkeypatch, expect):
    rid = verified["id"]
    seen = sha256(verified["python_source"])
    entered, release = held(monkeypatch, runs, "_invalidate")
    editing, edited = in_thread(lambda: edit(api, rid))
    assert entered.wait(10)
    send = (lambda: approve(api, rid, expected_candidate_sha256=seen)) if expect else (lambda: raw_approve(api, rid))
    approval_thread, approved = in_thread(send)
    approval_thread.join(0.5)
    assert approval_thread.is_alive()
    release.set()
    editing.join(10), approval_thread.join(10)
    assert (edited[0].status_code, approved[0].status_code) == (200, 409 if expect else 422)
    assert ("stale" in approved[0].json()["detail"]) == expect
    wait(api, rid)


@pytest.mark.parametrize("unchanged", ["test_cases", "python_source", "status"])
def test_a_patch_that_changes_nothing_keeps_the_approval(api, verified, unchanged):
    rid = verified["id"]
    assert approve(api, rid).status_code == 201
    assert api.patch(f"/api/runs/{rid}", json={unchanged: verified[unchanged]}).status_code == 200
    assert export(api, rid)["latest_human_decision"] == "approve"
    assert approve(api, rid).status_code == 201


# ---------- approval names the candidate that was inspected ----------

def raw_approve(api, rid, **extra):
    """An approve request exactly as given, without the hash the approve() helper adds."""
    return api.post(f"/api/runs/{rid}/reviews", json={"reviewer": "r", "decision": "approve"} | extra)


@pytest.mark.parametrize("extra", [{}, {"expected_candidate_sha256": None}], ids=["absent", "null"])
def test_approval_without_the_candidate_hash_is_refused(api, verified, extra):
    response = raw_approve(api, verified["id"], **extra)
    assert response.status_code == 422 and "expected_candidate_sha256 is required" in response.json()["detail"]
    assert api.get(f"/api/runs/{verified['id']}/reviews").json() == []


@pytest.mark.parametrize("wrong", ["", "0" * 64, "earlier"], ids=["empty", "incorrect", "stale"])
def test_approval_with_a_wrong_candidate_hash_is_refused(api, verified, settled, wrong):
    rid = verified["id"]
    if wrong == "earlier":  # the hash of the candidate that was replaced after it was read
        wrong = sha256(verified["python_source"])
        api.post(f"/api/runs/{rid}/candidate", json={"python_source": candidate_source(31), "editor": "e"})
        wait(api, rid)
        settled()
    response = raw_approve(api, rid, expected_candidate_sha256=wrong)
    assert response.status_code == 409 and "stale" in response.json()["detail"]


@pytest.mark.parametrize("decision", ["reject", "needs_changes"])
def test_reject_and_edit_decisions_need_no_hash(api, verified, decision):
    response = api.post(f"/api/runs/{verified['id']}/reviews", json={"reviewer": "r", "decision": decision})
    assert response.status_code == 201


# ---------- what the server vouches for ----------

def evidence_view(api, rid):
    return api.get(f"/api/runs/{rid}/evidence").json()


@pytest.mark.parametrize("extra", [{}, {"expected_evidence_revision": None}], ids=["absent", "null"])
def test_approval_without_the_evidence_revision_is_refused(api, verified, extra):
    response = raw_approve(api, verified["id"], expected_candidate_sha256=sha256(verified["python_source"]), **extra)
    assert response.status_code == 422 and "expected_evidence_revision is required" in response.json()["detail"]
    assert export(api, verified["id"])["latest_human_decision"] is None


def test_genuine_eligible_evidence_is_trusted(api, verified):
    view = evidence_view(api, verified["id"])
    assert view["trust"] == {"server_generated": True, "approval_eligible": True, "approval_blockers": [],
                             "evidence_revision": api.get(f"/api/runs/{verified['id']}").json()["trust"]["evidence_revision"]}
    assert view["execution"]["status"] == "real_sandbox"
    assert export(api, verified["id"])["evidence_view"]["trust"] == view["trust"]


def test_genuine_mismatch_evidence_is_trusted_but_not_eligible(api, docker_mode, settled):
    run = wait(api, create(api, python_source=candidate_source(90), business_rules=[RULE])["id"])
    settled()
    view = evidence_view(api, run["id"])
    assert view["trust"]["server_generated"] and not view["trust"]["approval_eligible"]
    assert "Not every test case matched" in view["trust"]["approval_blockers"][0]
    assert view["execution"]["status"] == "real_sandbox" and view["execution"]["failing_cases"]
    refused = raw_approve(api, run["id"], expected_candidate_sha256=sha256(run["python_source"]))
    assert refused.status_code == 409
    assert evidence_view(api, run["id"]) == view  # refusing hides and changes nothing


def test_genuine_evidence_of_a_failed_run_is_trusted(api, docker_mode, settled, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("after the baseline")

    monkeypatch.setattr(orchestration, "mutate", broken)
    run = wait(api, create(api)["id"])
    settled()
    view = evidence_view(api, run["id"])
    assert run["status"] == "failed" and view["trust"]["server_generated"]
    assert view["trust"]["approval_blockers"] == ["the run is failed, not completed"]


def test_a_report_sent_during_a_run_is_not_sealed_with_it(api, docker_mode, settled, monkeypatch):
    """Publishing replaces every report field, so nothing a client slipped in gets the server's seal."""
    sent = {}

    def slip_in_a_report(*args, **kwargs):
        run = api.get("/api/runs").json()[0]
        _, evidence = forged(run["id"], run["cobol_source"], run["python_source"], {})
        sent.update(evidence["verification"])
        assert api.patch(f"/api/runs/{run['id']}", json={"verification": sent}).status_code == 200
        raise RuntimeError("after the baseline")

    monkeypatch.setattr(orchestration, "mutate", slip_in_a_report)
    run = wait(api, create(api)["id"])
    settled()
    view = evidence_view(api, run["id"])
    assert view["trust"]["server_generated"]
    assert view["verification"] == view["evidence"]["verification"] != sent


def test_client_supplied_sandbox_evidence_is_not_presented_as_real(client):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X",
                                         "python_source": "print(1)\n"}).json()["id"]
    cases, evidence = forged(rid, "X", "print(1)\n", {})
    client.patch(f"/api/runs/{rid}", json={
        "status": "running", "test_cases": cases, "evidence": evidence, "verification": evidence["verification"],
        "trust": {"server_generated": True, "approval_eligible": True, "approval_blockers": []}})
    client.patch(f"/api/runs/{rid}", json={"status": "completed"})
    view = evidence_view(client, rid)
    assert view["trust"]["server_generated"] is False and view["trust"]["approval_eligible"] is False
    assert view["execution"]["status"] == "not_run" and view["execution"]["cases_executed"] == 0
    assert view["evidence"]["execution_mode"] == "docker" and view["verification"]  # still visible as sent
    document = export(client, rid)
    assert document["provenance"]["execution"]["status"] == "not_run"
    assert document["provenance"]["extraction"]["execution_mode"] is None
    assert "not trusted execution evidence" in document["notice"]
    assert view["execution_modes"] == ["docker"]  # the stamps as sent; `execution` is what is vouched for


def test_a_repair_attempt_on_unsealed_evidence_records_no_execution_mode(api, docker_mode, settled, monkeypatch):
    run = wait(api, create(api, python_source=candidate_source(90), business_rules=[RULE])["id"])
    settled()
    with db.connect() as c:
        c.execute("UPDATE runs SET evidence_seal = NULL WHERE id = ?", (run["id"],))
    fake_repairer(monkeypatch)
    response = api.post(f"/api/runs/{run['id']}/repair-proposals",
                        json={"expected_candidate_sha256": sha256(run["python_source"])})
    assert response.status_code < 300, response.text
    assert api.get(f"/api/runs/{run['id']}/repair-proposals").json()[0]["execution_mode_before"] is None


def test_nothing_but_the_real_docker_runner_is_recorded_as_docker():
    """Guards the only path to docker-labelled evidence; the docker_mode fixture patches it in tests."""
    assert sandbox.DEFAULT_RUNNER is subprocess.run
    assert sandbox._resolve(None)[1] == "docker"
    assert sandbox._resolve(lambda *a, **k: None)[1] == "mock"
