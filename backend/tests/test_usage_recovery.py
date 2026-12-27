"""Usage the database refuses is kept, shown as pending, and stored exactly once."""
import sqlite3
import threading

import pytest

from app import usage_store
from app.config import settings
from app.pipeline_runtime.store import SqliteRunStore
from tests.test_pipeline_runtime import api, create, gemini, wait  # noqa: F401  (fixtures)

CALL = dict.fromkeys(usage_store.COLUMNS) | {
    "operation": "repair", "requested_model": "m", "duration_ms": 1, "retries": 0, "outcome": "ok"}


def refuse(*_):
    raise sqlite3.OperationalError("database is locked")


def saved_status(export):
    """The status as the downloaded file keeps it."""
    (line,) = [l for l in export.json()["provenance"]["limitations"] if l.startswith("AI usage status at export: ")]
    assert "does not mean zero tokens or zero cost" in line
    return line.split(": ")[1].split(".")[0]


def ai_usage(api, rid):
    response = api.get(f"/api/runs/{rid}/ai-usage")
    return response.headers["X-AI-Usage-Status"], [c for c in response.json()["calls"] if c["operation"] == "repair"]


def test_repeated_failure_stays_pending_then_recovers_once(api, monkeypatch):
    rid = create(api)["id"]
    wait(api, rid)
    insert = usage_store._insert
    monkeypatch.setattr(usage_store, "_insert", refuse)
    usage_store.save(rid, None, [CALL])
    for _ in range(3):
        assert ai_usage(api, rid) == ("pending", [])
    export = api.get(f"/api/runs/{rid}/export")
    assert export.headers["X-AI-Usage-Status"] == saved_status(export) == "pending" and api.get(f"/api/runs/{rid}").json()["status"] == "completed"
    monkeypatch.setattr(usage_store, "_insert", insert)
    kept = next(usage_store._outbox().glob("*.json"))
    content = kept.read_bytes()
    status, rows = ai_usage(api, rid)
    assert saved_status(api.get(f"/api/runs/{rid}/export")) == "recorded"
    assert status == "recorded" and len(rows) == 1
    assert rows[0]["total_tokens"] is None and rows[0]["estimated_cost_usd"] is None  # unknown, never zero
    kept.write_bytes(content)  # as if the process stopped between the commit and removing the file
    assert ai_usage(api, rid) == ("recorded", rows) and not kept.exists()


def test_usage_that_nothing_can_keep_is_reported_unavailable(api, monkeypatch):
    rid = create(api)["id"]
    wait(api, rid)
    monkeypatch.setattr(usage_store, "_insert", refuse)
    monkeypatch.setattr(usage_store.os, "replace", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    usage_store.save(rid, None, [CALL])
    assert ai_usage(api, rid) == ("unavailable", [])
    assert saved_status(api.get(f"/api/runs/{rid}/export")) == "unavailable"


def test_a_browser_on_an_allowed_origin_can_read_the_status_and_others_cannot(api):
    rid = create(api)["id"]
    wait(api, rid)
    for path in (f"/api/runs/{rid}/ai-usage", f"/api/runs/{rid}/export"):
        allowed = api.get(path, headers={"Origin": settings.cors_origins[0]})
        assert "X-AI-Usage-Status" in allowed.headers["access-control-expose-headers"]
        assert allowed.headers["access-control-allow-origin"] == settings.cors_origins[0]
        other = api.get(path, headers={"Origin": "http://elsewhere.example"})
        assert "access-control-allow-origin" not in other.headers


@pytest.mark.parametrize("failures", [1, 2])
def test_a_run_completes_and_its_own_usage_survives_failed_writes(api, monkeypatch, failures):
    insert, settle, left, settled = usage_store._insert, SqliteRunStore.settle, [failures], threading.Event()

    def flaky(conn, rows):
        if left[0]:
            left[0] -= 1
            refuse()
        insert(conn, rows)

    def settling(*args):
        again = settle(*args)
        settled.set()
        return again

    monkeypatch.setattr(usage_store, "_insert", flaky)
    monkeypatch.setattr(SqliteRunStore, "settle", settling)
    rid = create(api)["id"]
    assert wait(api, rid)["status"] == "completed" and settled.wait(20)
    for _ in range(2):
        response = api.get(f"/api/runs/{rid}/ai-usage")
        assert response.headers["X-AI-Usage-Status"] == "recorded"
        assert [c["operation"] for c in response.json()["calls"]] == ["translation"]
