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

# v2 tables: projects, immutable source snapshots, candidate versions and governance records.
SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  target_runtime TEXT NOT NULL DEFAULT 'python-3.11',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  digest TEXT NOT NULL,
  file_count INTEGER NOT NULL,
  total_bytes INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (project_id, digest)
);
CREATE TABLE IF NOT EXISTS snapshot_files (
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  path TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  content TEXT NOT NULL,
  PRIMARY KEY (snapshot_id, path)
);
CREATE TRIGGER IF NOT EXISTS snapshots_immutable BEFORE UPDATE ON snapshots
  BEGIN SELECT RAISE(ABORT, 'snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS snapshot_files_immutable BEFORE UPDATE ON snapshot_files
  BEGIN SELECT RAISE(ABORT, 'snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS snapshots_kept BEFORE DELETE ON snapshots
  BEGIN SELECT RAISE(ABORT, 'snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS snapshot_files_kept BEFORE DELETE ON snapshot_files
  BEGIN SELECT RAISE(ABORT, 'snapshots are immutable'); END;
CREATE TABLE IF NOT EXISTS checkpoints (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  name TEXT NOT NULL,
  created_by TEXT NOT NULL,
  entries TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS data_artifacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  path TEXT NOT NULL,
  dataset TEXT NOT NULL,
  member TEXT,
  dsorg TEXT,
  recfm TEXT,
  lrecl INTEGER,
  mode TEXT NOT NULL,
  byte_length INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  framed_sha256 TEXT,
  source_encoding TEXT,
  encoding_provenance TEXT NOT NULL,
  source TEXT NOT NULL,
  record_lengths TEXT,
  content BLOB NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS data_artifacts_immutable BEFORE UPDATE ON data_artifacts
  BEGIN SELECT RAISE(ABORT, 'data artifacts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS data_artifacts_kept BEFORE DELETE ON data_artifacts
  BEGIN SELECT RAISE(ABORT, 'data artifacts are immutable'); END;
CREATE TABLE IF NOT EXISTS workflow_reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  run_id INTEGER NOT NULL,
  snapshot_id INTEGER NOT NULL,
  candidate_sha256 TEXT NOT NULL,
  reviewer TEXT NOT NULL,
  decision TEXT NOT NULL,
  comment TEXT NOT NULL,
  evidence_revision TEXT NOT NULL,
  evidence TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS workflow_reviews_immutable BEFORE UPDATE ON workflow_reviews
  BEGIN SELECT RAISE(ABORT, 'review history is kept'); END;
CREATE TRIGGER IF NOT EXISTS workflow_reviews_kept BEFORE DELETE ON workflow_reviews
  BEGIN SELECT RAISE(ABORT, 'review history is kept'); END;
CREATE TABLE IF NOT EXISTS snapshot_origins (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  repository TEXT NOT NULL,
  ref TEXT NOT NULL,
  commit_sha TEXT NOT NULL,
  subdirectory TEXT NOT NULL DEFAULT '',
  skipped_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS target_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  candidate_sha256 TEXT NOT NULL,
  python_source TEXT NOT NULL,
  origin TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (run_id, version)
);
CREATE TABLE IF NOT EXISTS rule_contracts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  rule_id TEXT NOT NULL,
  cobol_sha256 TEXT NOT NULL,
  provenance TEXT NOT NULL,
  reviewer TEXT,
  contract TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  candidate_sha256 TEXT,
  operation TEXT NOT NULL,
  requested_model TEXT NOT NULL,
  model TEXT,
  duration_ms INTEGER NOT NULL,
  input_tokens INTEGER,
  output_tokens INTEGER,
  total_tokens INTEGER,
  retries INTEGER NOT NULL,
  outcome TEXT NOT NULL,
  estimated_cost_usd REAL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_usage_batches (
  id TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS repair_proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  snapshot_id INTEGER,
  base_version INTEGER,
  base_sha256 TEXT NOT NULL,
  suite_sha256 TEXT NOT NULL,
  attempt INTEGER NOT NULL,
  status TEXT NOT NULL,
  proposed_source TEXT,
  proposed_sha256 TEXT,
  reason TEXT NOT NULL DEFAULT '',
  uncertainties TEXT,
  mismatched_before INTEGER NOT NULL DEFAULT 0,
  execution_mode_before TEXT,
  error_code TEXT,
  model TEXT,
  created_at TEXT NOT NULL,
  decided_by TEXT,
  decided_at TEXT
);
CREATE TABLE IF NOT EXISTS deployments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  snapshot_id INTEGER,
  status TEXT NOT NULL,
  cobol_sha256 TEXT NOT NULL,
  candidate_sha256 TEXT NOT NULL,
  suite_sha256 TEXT NOT NULL,
  evidence_sha256 TEXT NOT NULL,
  host TEXT NOT NULL,
  environment TEXT NOT NULL DEFAULT 'unlabelled',
  folder TEXT NOT NULL,
  directory TEXT,
  files TEXT,
  integrity TEXT,
  requested_by TEXT NOT NULL,
  approved_by TEXT,
  error_code TEXT,
  created_at TEXT NOT NULL,
  decided_at TEXT
);
CREATE TABLE IF NOT EXISTS workflow_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
  side TEXT NOT NULL,
  status TEXT NOT NULL,
  candidate TEXT NOT NULL,
  candidate_sha256 TEXT NOT NULL,
  plan_sha256 TEXT NOT NULL,
  scenario TEXT NOT NULL,
  scenario_sha256 TEXT NOT NULL,
  steps TEXT NOT NULL,
  execution TEXT,
  error_code TEXT,
  created_at TEXT NOT NULL,
  finished_at TEXT,
  origin TEXT,
  stage TEXT,
  problems TEXT,
  request_sha256 TEXT,
  parent_run_id INTEGER,
  ai_calls TEXT
);
CREATE TABLE IF NOT EXISTS mainframe_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  deployment_id INTEGER REFERENCES deployments(id) ON DELETE CASCADE,
  test_case_id TEXT,
  member TEXT,
  environment TEXT NOT NULL DEFAULT 'unlabelled',
  work TEXT,
  jobname TEXT,
  jobid TEXT,
  status TEXT NOT NULL,
  retcode TEXT,
  spool TEXT,
  expected TEXT,
  parity TEXT,
  requested_by TEXT NOT NULL,
  error_code TEXT,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
"""
JSON_COLS = ("business_rules", "verification", "mutation",
             "test_cases", "unsupported_constructs", "progress", "evidence", "source_map")

# v1 additive columns. Added to existing databases by migrate(); never dropped.
V1_COLUMNS = {
    "test_cases": "TEXT",
    "unsupported_constructs": "TEXT",
    "progress": "TEXT",
    "evidence": "TEXT",
}


V2_COLUMNS = {
    "repair_proposals": {"context": "TEXT"},
    "runs": {"project_id": "INTEGER", "snapshot_id": "INTEGER", "module_path": "TEXT",
             "source_map": "TEXT", "candidate_version": "INTEGER",
             "evidence_seal": "TEXT",  # written only by the pipeline; never part of a response
             "evidence_generation": "INTEGER",  # counts evidence publications
             "queued_action": "TEXT",  # "verify": the queued job only re-runs what is stored
             "submitted_from": "TEXT"},  # reported by the client that created the run
    "reviews": {"candidate_sha256": "TEXT", "suite_sha256": "TEXT", "candidate_version": "INTEGER",
                "snapshot_id": "INTEGER", "evidence_revision": "TEXT",
                "verification_state": "TEXT"},  # what the evidence showed at the decision; a record only
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connect():
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path, timeout=30)  # writers queue instead of failing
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


def migrate_v2(conn: sqlite3.Connection) -> list[str]:
    """Idempotently add the v2 tables and columns. Existing rows keep NULL in the new columns."""
    conn.executescript(SCHEMA_V2)
    added = []
    for table, columns in V2_COLUMNS.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, typ in columns.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")  # names from constants only
                added.append(f"{table}.{col}")
    existing = {r[1] for r in conn.execute("PRAGMA table_info(workflow_runs)")}
    for col, typ in (("origin", "TEXT"), ("stage", "TEXT"), ("problems", "TEXT"), ("request_sha256", "TEXT"),
                     ("parent_run_id", "INTEGER"), ("ai_calls", "TEXT")):
        if col not in existing:
            conn.execute(f"ALTER TABLE workflow_runs ADD COLUMN {col} {typ}")  # names from constants only
    if "runs.evidence_seal" in added:  # once: decisions made before evidence was sealed
        _retire_unsealed_approvals(conn)
    return added


def _retire_unsealed_approvals(conn: sqlite3.Connection) -> None:
    """Approvals stay in the history. This marker (governance.SYSTEM_TARGET) stops clients that read
    the review list from showing them as current."""
    conn.execute(
        "INSERT INTO reviews (run_id, reviewer, decision, comment, target, created_at) "
        "SELECT run_id, 'verishift', 'needs_changes', 'Approved before evidence was sealed; verify again', "
        "'system:inputs-changed', ? FROM reviews WHERE decision = 'approve' AND id IN "
        "(SELECT max(id) FROM reviews GROUP BY run_id)", (now(),))


def init_db() -> None:
    with connect() as c:
        c.executescript(SCHEMA)
        migrate(c)
        migrate_v2(c)
        c.execute("UPDATE workflow_runs SET status = 'incomplete', error_code = 'interrupted' "
                  "WHERE status IN ('queued', 'running')")
        # One backend process per database: a proposal still "generating" at startup was interrupted.
        c.execute("UPDATE repair_proposals SET status = 'failed', error_code = 'interrupted' "
                  "WHERE status = 'generating'")
        # An interrupted upload or submission may or may not have reached the mainframe: never retried.
        c.execute("UPDATE deployments SET status = 'failed', error_code = 'interrupted' WHERE status = 'deploying'")
        c.execute("UPDATE mainframe_jobs SET status = 'failed', error_code = 'interrupted' "
                  "WHERE status = 'submitting'")


def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k in JSON_COLS:
        if k in d and d[k] is not None:
            d[k] = json.loads(d[k])
    return d
