"""SQLite access for projects and immutable snapshots. Callers own the connection."""
from .. import db
from ..errors import api_error
from .ingest import snapshot_digest

# SQLite stores 64-bit integers; larger ids are not found rather than an overflow.
MAX_ID = 2**63 - 1


def get_project(conn, project_id: int) -> dict:
    row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise api_error(404, "project_not_found", "project not found")
    return dict(row)


def list_snapshots(conn, project_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM snapshots WHERE project_id = ? ORDER BY id", (project_id,))]


def get_snapshot(conn, project_id: int, snapshot_id: int | None) -> dict:
    """The requested snapshot of this project, or its newest one when no id is given."""
    get_project(conn, project_id)
    if snapshot_id is None:
        row = conn.execute("SELECT * FROM snapshots WHERE project_id = ? ORDER BY id DESC LIMIT 1",
                           (project_id,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM snapshots WHERE project_id = ? AND id = ?",
                           (project_id, snapshot_id)).fetchone()
    if row is None:
        raise api_error(404, "snapshot_not_found", "snapshot not found in this project")
    return dict(row)


def file_records(conn, snapshot_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT path, sha256, size_bytes FROM snapshot_files WHERE snapshot_id = ? ORDER BY path", (snapshot_id,))]


def file_contents(conn, snapshot_id: int) -> dict[str, str]:
    return {r["path"]: r["content"] for r in conn.execute(
        "SELECT path, content FROM snapshot_files WHERE snapshot_id = ?", (snapshot_id,))}


def add_origin(conn, snapshot_id: int, origin: dict) -> None:
    """Where an import came from. Appended: one file set can arrive from several commits."""
    conn.execute("INSERT INTO snapshot_origins (snapshot_id, repository, ref, commit_sha, subdirectory, "
                 "skipped_count, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (snapshot_id, origin["repository"], origin["ref"], origin["commit_sha"], origin["subdirectory"],
                  origin["skipped_count"], db.now()))


def list_origins(conn, snapshot_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT repository, ref, commit_sha, subdirectory, skipped_count, created_at FROM snapshot_origins "
        "WHERE snapshot_id = ? ORDER BY id", (snapshot_id,))]


def add_snapshot(conn, project_id: int, records: list[dict]) -> tuple[dict, bool]:
    """Insert, or return the identical existing snapshot. The caller holds BEGIN IMMEDIATE."""
    get_project(conn, project_id)
    digest = snapshot_digest(records)
    existing = conn.execute("SELECT * FROM snapshots WHERE project_id = ? AND digest = ?",
                            (project_id, digest)).fetchone()
    if existing:
        return dict(existing), False
    cur = conn.execute(
        "INSERT INTO snapshots (project_id, digest, file_count, total_bytes, created_at) VALUES (?, ?, ?, ?, ?)",
        (project_id, digest, len(records), sum(r["size_bytes"] for r in records), db.now()))
    conn.executemany(
        "INSERT INTO snapshot_files (snapshot_id, path, sha256, size_bytes, content) VALUES (?, ?, ?, ?, ?)",
        [(cur.lastrowid, r["path"], r["sha256"], r["size_bytes"], r["content"]) for r in records])
    return dict(conn.execute("SELECT * FROM snapshots WHERE id = ?", (cur.lastrowid,)).fetchone()), True
