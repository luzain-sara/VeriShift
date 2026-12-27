"""Where the sandbox-reliability and Member 2 backends share apply_update: the evidence seal,
approval retirement, and the AI usage written in the same transaction. Docker is MOCKED."""
from app import usage_store
from app.routers import runs
from app.schemas import RunResultsUpdate
from tests.conftest import approval
from tests.test_pipeline_runtime import api, create, gemini, wait  # noqa: F401  (fixtures)

CALL = dict.fromkeys(usage_store.COLUMNS) | {
    "operation": "repair", "requested_model": "m", "duration_ms": 1, "retries": 0, "outcome": "ok"}


def test_usage_stored_by_the_finishing_write_leaves_the_seal_valid(api, docker_mode, settled, monkeypatch):
    together, insert = [], usage_store.insert

    def spy(conn, run_id, candidate, calls):
        together.append(len(calls))
        insert(conn, run_id, candidate, calls)

    monkeypatch.setattr(usage_store, "insert", spy)
    rid = wait(api, create(api, python_source=None)["id"])["id"]  # translated, so Gemini is called
    settled()
    assert together and together[0] > 0, "the finishing write did not carry the usage"
    assert api.get(f"/api/runs/{rid}/ai-usage").json()["calls"]
    view = api.get(f"/api/runs/{rid}/evidence").json()
    assert view["trust"] == {"server_generated": True, "approval_eligible": True, "approval_blockers": [],
                             "evidence_revision": api.get(f"/api/runs/{rid}").json()["trust"]["evidence_revision"]}
    assert api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid)).status_code == 201


def test_rewriting_evidence_retires_approval_while_usage_is_written_alongside(api, docker_mode, settled):
    rid = wait(api, create(api)["id"])["id"]
    settled()
    assert api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid)).status_code == 201
    assert api.get(f"/api/runs/{rid}/export").json()["latest_human_decision"] == "approve"
    evidence = api.get(f"/api/runs/{rid}").json()["evidence"]
    evidence["limitations"] = [*evidence["limitations"], "rewritten outside the pipeline"]

    runs.apply_update(rid, RunResultsUpdate(evidence=evidence),
                      alongside=lambda conn, row: usage_store.insert(conn, rid, row["python_source"], [CALL]))

    export = api.get(f"/api/runs/{rid}/export").json()
    # The retirement is a row of its own. An unsealed run shows no current approval even without it,
    # so only the row shows that the merged writes still retire the decision.
    assert [r["target"] for r in export["reviews"]] == [None, runs.SYSTEM_TARGET]
    assert "overwritten through the API" in export["reviews"][-1]["comment"]
    assert export["latest_human_decision"] is None
    assert export["evidence_view"]["trust"]["server_generated"] is False
    assert any(c["operation"] == "repair" for c in export["ai_usage"])  # the usage was stored too
