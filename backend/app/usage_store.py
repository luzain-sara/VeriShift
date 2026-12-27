"""Stored Gemini usage rows. Rows the database refuses are kept in files and stored later."""
import json
import logging
import os
from pathlib import Path
import sqlite3
import uuid

from . import db, governance
from .config import settings

log = logging.getLogger(__name__)
_lost: set[tuple[str, int]] = set()  # (database, run) whose usage could not be kept anywhere

COLUMNS = ("operation", "requested_model", "model", "duration_ms", "input_tokens", "output_tokens",
           "total_tokens", "retries", "outcome", "estimated_cost_usd")


def _rows(run_id: int, candidate: str | None, calls: list[dict]) -> list[list]:
    return [[run_id, governance.sha(candidate), db.now(), *(call[k] for k in COLUMNS)] for call in calls]


def _insert(conn, rows: list[list]) -> None:
    conn.executemany(
        f"INSERT INTO ai_usage (run_id, candidate_sha256, created_at, {', '.join(COLUMNS)}) "
        f"VALUES ({', '.join('?' * (len(COLUMNS) + 3))})", rows)  # column names are constants


def insert(conn, run_id: int, candidate: str | None, calls: list[dict]) -> None:
    """Within the caller's transaction; the run must exist."""
    _insert(conn, _rows(run_id, candidate, calls))


def _write(batch: dict) -> None:
    """Rows and batch marker commit together, so writing a batch again adds nothing."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run = c.execute("SELECT created_at FROM runs WHERE id = ?", (batch["run_id"],)).fetchone()
        # A run created after the usage was recorded is not the run it belongs to (replaced database).
        if run is None or run["created_at"] > batch["rows"][0][2]:
            return
        if c.execute("INSERT OR IGNORE INTO ai_usage_batches (id) VALUES (?)", (batch["id"],)).rowcount:
            _insert(c, batch["rows"])


def _outbox() -> Path:
    return settings.db_path.with_name(settings.db_path.name + ".usage-pending")


def _keep(batch: dict) -> None:
    """A durable file beside the database, for when the database will not take the rows."""
    try:
        _outbox().mkdir(parents=True, exist_ok=True)
        target = _outbox() / f"{batch['run_id']}-{batch['id']}.json"
        partial = target.with_suffix(".tmp")
        with open(partial, "w", encoding="utf-8") as f:
            json.dump(batch, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(partial, target)
    except OSError as e:
        _lost.add((str(settings.db_path), batch["run_id"]))
        log.error("AI usage of run %s is lost: neither the database nor a file took it (%s)",
                  batch["run_id"], type(e).__name__)


def save(run_id: int, candidate: str | None, calls: list[dict]) -> None:
    """candidate: the Python the run has after the operation (None when there is none).
    Never raises for storage failures: the rows are kept for replay() instead."""
    if not calls:
        return
    batch = {"id": uuid.uuid4().hex, "run_id": run_id, "rows": _rows(run_id, candidate, calls)}
    try:
        _write(batch)
    except (sqlite3.Error, OSError) as e:
        log.warning("AI usage of run %s is pending (%s)", run_id, type(e).__name__)
        _keep(batch)


def replay() -> None:
    """One attempt at each pending batch, oldest first; stops when the database still refuses."""
    try:
        pending = sorted(_outbox().glob("*.json"), key=lambda path: path.stat().st_mtime)
    except OSError:
        return
    for path in pending:
        try:
            _write(json.loads(path.read_text(encoding="utf-8")))
            path.unlink(missing_ok=True)
        except sqlite3.Error:
            return
        except (OSError, ValueError, LookupError, TypeError) as e:  # left in place: still "pending"
            log.error("pending AI usage file %s cannot be replayed (%s)", path.name, type(e).__name__)


def status(run_id: int) -> str:
    """"recorded": no usage is known to be missing. "pending": some waits in a file to be stored.
    "unavailable": some could not be kept (known only until the process restarts)."""
    if any(_outbox().glob(f"{run_id}-*.json")):
        return "pending"
    return "unavailable" if (str(settings.db_path), run_id) in _lost else "recorded"


def listing(conn, run_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM ai_usage WHERE run_id = ? ORDER BY id", (run_id,))]
