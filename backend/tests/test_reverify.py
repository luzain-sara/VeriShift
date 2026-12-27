"""Re-verification, evidence revisions, legacy output, completeness and the source manifest.

Everything here uses the fake runner: no program is executed."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import db, pipeline_hooks, pipeline_runtime
from app.main import app
from app.pipeline.intelligence import IntelligenceError
from app.reports import MutationCompleteness, MutationReport
from tests.conftest import approval
from tests.test_provenance_metadata import rewrite_results
from tests.test_pipeline_runtime import api, create, gemini, wait  # noqa: F401 - fixtures


@pytest.fixture
def verified(api, docker_mode, settled):
    run = wait(api, create(api)["id"])
    settled()
    assert run["status"] == "completed", run["progress"]
    return run


def reverify(api, run):
    return api.post(f"/api/runs/{run['id']}/reverify",
                    json={"expected_candidate_sha256": approval(api, run["id"])["expected_candidate_sha256"]})


def export(api, rid):
    return api.get(f"/api/runs/{rid}/export").json()


def versions(api, rid):
    return api.get(f"/api/runs/{rid}/versions").json()


def stored_row(rid):
    with db.connect() as c:
        return dict(c.execute("SELECT * FROM runs WHERE id = ?", (rid,)).fetchone())


def no_gateway(**kwargs):
    raise IntelligenceError("configuration", "not configured")


def test_reverify_retires_the_approval_and_adds_neither_review_nor_version(api, verified, settled):
    rid = verified["id"]
    body = approval(api, rid)
    assert api.post(f"/api/runs/{rid}/reviews", json=body).status_code == 201
    before, history = export(api, rid), versions(api, rid)
    calls = api.get(f"/api/runs/{rid}/ai-usage").json()["calls"]

    accepted = reverify(api, verified)
    assert accepted.status_code == 202 and accepted.json()["reverification"] == "queued"
    run = wait(api, rid)
    settled()

    after = export(api, rid)
    assert run["status"] == "completed" and run["evidence"]["verification"]["matched"] > 0
    assert run["trust"]["evidence_revision"] != body["expected_evidence_revision"]
    assert after["latest_human_decision"] is None and before["latest_human_decision"] == "approve"
    assert after["reviews"] == before["reviews"] and versions(api, rid) == history
    assert api.get(f"/api/runs/{rid}/ai-usage").json()["calls"] == calls  # no model was asked
    assert any(line.startswith("Re-verification only") for line in run["evidence"]["limitations"])
    # the revision the reviewer saw no longer authorizes anything; the new one does
    refused = api.post(f"/api/runs/{rid}/reviews", json=body)
    assert refused.status_code == 409 and refused.json()["detail"].startswith("stale")
    assert api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid)).status_code == 201


@pytest.mark.parametrize("change, status, code", [
    ({"expected_candidate_sha256": "0" * 64}, 409, "stale_candidate"),
    ({}, 422, None),
])
def test_reverify_refusals_change_nothing(api, verified, change, status, code):
    before = stored_row(verified["id"])
    response = api.post(f"/api/runs/{verified['id']}/reverify", json=change)
    assert response.status_code == status
    assert code is None or code in response.text
    assert stored_row(verified["id"]) == before


def test_without_a_worker_the_evidence_is_left_intact(api, verified, monkeypatch):
    before = stored_row(verified["id"])
    body = {"expected_candidate_sha256": approval(api, verified["id"])["expected_candidate_sha256"]}
    monkeypatch.setattr(pipeline_hooks, "can_verify", lambda: False)
    response = api.post(f"/api/runs/{verified['id']}/reverify", json=body)
    assert response.status_code == 503 and "verification_unavailable" in response.text
    assert stored_row(verified["id"]) == before


def test_only_one_of_two_requests_is_accepted_and_cancel_frees_the_run(api, verified, monkeypatch):
    rid = verified["id"]
    body = {"expected_candidate_sha256": approval(api, rid)["expected_candidate_sha256"]}
    real = pipeline_hooks.request_verify
    monkeypatch.setattr(pipeline_hooks, "request_verify", lambda *a: None)  # accepted, not yet picked up
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(r.status_code for r in pool.map(
            lambda _: api.post(f"/api/runs/{rid}/reverify", json=body), range(2)))
    assert codes == [202, 409]
    stale = api.get(f"/api/runs/{rid}").json()
    assert stale["evidence"] is None and stale["verification"] is None  # stale evidence is not shown
    assert api.post(f"/api/runs/{rid}/cancel", json={"editor": "e"}).status_code == 200
    monkeypatch.setattr(pipeline_hooks, "request_verify", real)
    assert api.post(f"/api/runs/{rid}/reverify", json=body).status_code == 202
    assert wait(api, rid)["status"] == "completed"


def test_a_queued_request_resumes_after_a_restart_without_gemini(gemini, docker_mode, monkeypatch):
    with TestClient(app) as first:
        rid = wait(first, create(first)["id"])["id"]
        with monkeypatch.context() as held:
            held.setattr(pipeline_hooks, "request_verify", lambda *a: None)
            assert reverify(first, {"id": rid}).status_code == 202
    monkeypatch.setattr(pipeline_runtime, "GoogleGeminiGateway", no_gateway)
    with TestClient(app) as second:
        assert wait(second, rid)["status"] == "completed"
        assert reverify(second, {"id": rid}).status_code == 202  # and new requests work without a model
        assert wait(second, rid)["status"] == "completed"


def test_a_legacy_match_with_replacement_characters_is_unavailable(api, verified):
    rid = verified["id"]

    def lose_bytes(result):
        result["stdout"] = "total \ufffd\n"
        result.pop("undecoded_sha256", None)

    rewrite_results(rid, lose_bytes, reseal=True)
    before = stored_row(rid)
    run = api.get(f"/api/runs/{rid}").json()
    view = api.get(f"/api/runs/{rid}/evidence").json()
    document = export(api, rid)
    for report in (run["verification"], view["evidence"]["verification"], document["run"]["verification"]):
        assert {case["verdict"] for case in report["cases"]} == {"unavailable"} and report["matched"] == 0
    assert not run["trust"]["approval_eligible"]
    assert api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid)).status_code == 409
    assert stored_row(rid) == before  # history and seal are preserved


def test_completeness_and_source_files_are_reported(api, verified):
    mutation = verified["evidence"]["mutation"]
    completeness = mutation["completeness"]
    assert completeness["evaluated"] == mutation["total"]
    assert completeness["score_denominator"] == mutation["total"] - mutation["invalid"]
    assert completeness["complete"] == (not (completeness["inconclusive"] or completeness["untested"]
                                             or completeness["not_rescored"] or completeness["limit_reached"]))
    files = {f["path"]: f for f in verified["source_files"]}
    assert set(files) == {"program.cbl", "program.py"}
    assert all(set(f) == {"path", "language", "role", "sha256"} for f in files.values())
    assert files["program.py"]["sha256"] == approval(api, verified["id"])["expected_candidate_sha256"]
    listed = api.get("/api/runs").json()[0]
    assert "trust" not in listed and "source_files" not in listed


def test_a_partial_analysis_cannot_be_marked_complete():
    counts = dict(limit_reached=False, planned=2, evaluated=1, killed=1, survived=0, timeout=0, invalid=0,
                  inconclusive=0, untested=1, not_rescored=0, score_denominator=1)
    report = dict(execution_mode="mock", candidate_sha256="0" * 64, total=1, killed=1, survived=0, timeout=0,
                  invalid=0, score=1.0, mutants=[{"id": "M1", "operator": "o", "line": 1,
                                                  "description": "d", "status": "killed", "killed_by": ["I1"], "source_sha256": "0" * 64}])
    assert MutationReport(**report).completeness is None  # older records stay readable, never "complete"
    MutationReport(**report, completeness=MutationCompleteness(complete=False, **counts))
    with pytest.raises(ValidationError):
        MutationReport(**report, completeness=MutationCompleteness(complete=True, **counts))


def test_the_contract_names_the_ai_usage_header():
    paths = app.openapi()["paths"]
    for path in ("/api/runs/{run_id}/ai-usage", "/api/runs/{run_id}/export"):
        header = paths[path]["get"]["responses"]["200"]["headers"]["X-AI-Usage-Status"]
        assert header["schema"]["enum"] == ["recorded", "pending", "unavailable"]


def test_an_approval_from_before_revisions_does_not_survive_a_reverification(api, verified, monkeypatch):
    rid = verified["id"]
    assert api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid)).status_code == 201
    with db.connect() as c:  # as stored before this change
        c.execute("UPDATE reviews SET evidence_revision = NULL WHERE run_id = ?", (rid,))
        c.execute("UPDATE runs SET evidence_generation = NULL WHERE id = ?", (rid,))
    assert export(api, rid)["latest_human_decision"] == "approve"
    monkeypatch.setattr(pipeline_hooks, "request_verify", lambda *a: None)
    assert reverify(api, verified).status_code == 202
    assert export(api, rid)["latest_human_decision"] is None
    assert api.post(f"/api/runs/{rid}/cancel", json={"editor": "e"}).status_code == 200
    assert export(api, rid)["latest_human_decision"] is None
