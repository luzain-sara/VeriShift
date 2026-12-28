"""SQLite migration: an old (pre-v1) database gains v1 columns without data loss."""
import sqlite3
from app import db
from app.config import settings

OLD_SCHEMA = """
CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', cobol_source TEXT NOT NULL, python_source TEXT,
  business_rules TEXT, verification TEXT, mutation TEXT, created_at TEXT NOT NULL);
"""


def test_old_db_migrated_without_data_loss(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path); c.executescript(OLD_SCHEMA)
    c.execute("INSERT INTO runs (name, cobol_source, verification, created_at) "
              "VALUES ('legacy', 'X', '{\"total\": 1}', '2026-01-01T00:00:00+00:00')")
    c.commit(); c.close()
    monkeypatch.setattr(settings, "db_path", path)
    db.init_db()
    db.init_db()  # idempotent
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
        assert set(db.V1_COLUMNS) <= cols
        row = db.row_to_dict(conn.execute("SELECT * FROM runs").fetchone())
    assert row["name"] == "legacy" and row["verification"] == {"total": 1}
    assert row["progress"] is None and row["evidence"] is None


def test_legacy_row_served_by_api(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path); c.executescript(OLD_SCHEMA)
    c.execute("INSERT INTO runs (name, cobol_source, created_at) VALUES ('legacy','X','2026-01-01T00:00:00+00:00')")
    c.commit(); c.close()
    monkeypatch.setattr(settings, "db_path", path)
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as client:
        r = client.get("/api/runs/1")
    assert r.status_code == 200 and r.json()["progress"] is None


def test_existing_session1_database_file_migrates(tmp_path, monkeypatch):
    """Migrate a COPY of the real pre-v1 dev database created by the first smoke test."""
    import shutil
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "data" / "verishift.db"
    if not src.exists():
        import pytest
        pytest.skip("no pre-existing dev database on this machine")
    dst = tmp_path / "copy.db"
    shutil.copy(src, dst)
    before = sqlite3.connect(dst)
    cols_before = {r[1] for r in before.execute("PRAGMA table_info(runs)")}
    n_runs = before.execute("SELECT count(*) FROM runs").fetchone()[0]
    reviews = before.execute("SELECT id, run_id, reviewer, decision, comment FROM reviews ORDER BY id").fetchall()
    before.close()
    monkeypatch.setattr(settings, "db_path", dst)
    db.init_db()
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
        assert set(db.V1_COLUMNS) <= cols and cols_before <= cols
        assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == n_runs
        after = [tuple(r) for r in conn.execute("SELECT id, run_id, reviewer, decision, comment FROM reviews ORDER BY id")]
    assert after[:len(reviews)] == reviews  # no recorded decision is changed or lost
    # approvals made before evidence was sealed are retired by an added system entry, never edited
    assert all(r[2] == "verishift" and r[3] == "needs_changes" for r in after[len(reviews):])
