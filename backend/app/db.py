"""SQLite persistence. JSON blobs hold reports from the verification engine."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  cobol_source TEXT NOT NULL,
  python_source TEXT,
  business_rules TEXT,
  verification TEXT,
  mutation TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  reviewer TEXT NOT NULL,
  decision TEXT NOT NULL,
  comment TEXT NOT NULL DEFAULT '',
  target TEXT,
  created_at TEXT NOT NULL
);
"""
JSON_COLS = ("business_rules", "verification", "mutation",
             "test_cases", "unsupported_constructs", "progress", "evidence")

# v1 additive columns. Added to existing databases by migrate(); never dropped.
V1_COLUMNS = {
    "test_cases": "TEXT",
    "unsupported_constructs": "TEXT",
    "progress": "TEXT",
    "evidence": "TEXT",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connect():
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def migrate(conn: sqlite3.Connection) -> list[str]:
    """Idempotently add missing v1 columns. Returns the columns that were added."""
    existing = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
    added = []
    for col, typ in V1_COLUMNS.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE runs ADD COLUMN {col} {typ}")  # names from constant only
            added.append(col)
    return added


def init_db() -> None:
    with connect() as c:
        c.executescript(SCHEMA)
        migrate(c)


def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k in JSON_COLS:
        if k in d and d[k] is not None:
            d[k] = json.loads(d[k])
    return d
