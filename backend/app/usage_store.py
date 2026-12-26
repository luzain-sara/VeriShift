"""Stored Gemini usage rows."""
from . import db, governance

COLUMNS = ("operation", "requested_model", "model", "duration_ms", "input_tokens", "output_tokens",
           "total_tokens", "retries", "outcome", "estimated_cost_usd")


def save(run_id: int, candidate: str | None, calls: list[dict]) -> None:
    """candidate: the Python the run has after the operation (None when there is none)."""
    if not calls:
        return
    with db.connect() as c:
        if c.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone() is None:
            return
        insert(c, run_id, candidate, calls)


def insert(conn, run_id: int, candidate: str | None, calls: list[dict]) -> None:
    """Within the caller's transaction; the run must exist."""
    conn.executemany(
        f"INSERT INTO ai_usage (run_id, candidate_sha256, created_at, {', '.join(COLUMNS)}) "
        f"VALUES ({', '.join('?' * (len(COLUMNS) + 3))})",  # column names are constants
        [(run_id, governance.sha(candidate), db.now(), *(call[k] for k in COLUMNS)) for call in calls])


def listing(conn, run_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM ai_usage WHERE run_id = ? ORDER BY id", (run_id,))]
