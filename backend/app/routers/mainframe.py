"""Optional z/OSMF connector routes. Without a server-side profile they answer 503 and nothing else
in the API is affected."""
from typing import Literal, Optional

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from .. import db
from ..errors import api_error
from ..projects import store, zosmf
from ..projects.ingest import MAX_FILES, ImportRejected
from .projects import ImportResponse, ProjectId

router = APIRouter(prefix="/api", tags=["mainframe"])


class DatasetSelection(BaseModel):
    dataset: str = Field(..., max_length=44)
    members: Optional[list[str]] = Field(default=None, max_length=MAX_FILES, description="default: all members")
    kind: Literal["program", "copybook"] = "program"


class MainframeImport(BaseModel):
    sources: list[DatasetSelection] = Field(..., min_length=1, max_length=20)
    resolve_copybooks: bool = Field(default=False, description="fetch only the copybooks the programs COPY, "
                                    "searching the copybook sources in order")


def _call(function, *args):
    try:
        return function(*args)
    except zosmf.MainframeError as e:
        raise api_error(e.status, e.code, e.message)
    except ImportRejected as e:
        raise api_error(422, "invalid_import", "the members were rejected; nothing was stored", issues=e.issues)


@router.get("/mainframe/status")
def status():
    """Whether a profile is configured. Makes no connection and reveals no user or password."""
    try:
        connection = zosmf.profile()
    except zosmf.MainframeError as e:
        return {"configured": False, "host": None, "allowed_datasets": [], "problem": e.message}
    return {"configured": True, "host": connection.host, "allowed_datasets": list(connection.allowed),
            "problem": None}


@router.post("/mainframe/test")
def test_connection():
    """Connect, authenticate and list the allowed datasets."""
    connection = _call(zosmf.profile)
    names, truncated = _call(zosmf.list_datasets, connection)
    return {"ok": True, "host": connection.host, "datasets_visible": len(names), "truncated": truncated}


@router.get("/mainframe/datasets")
def datasets():
    names, truncated = _call(zosmf.list_datasets, _call(zosmf.profile))
    return {"datasets": names, "truncated": truncated}


@router.get("/mainframe/datasets/{dataset}/members")
def members(dataset: str):
    names, truncated = _call(zosmf.list_members, _call(zosmf.profile), dataset)
    return {"dataset": dataset.upper(), "members": names, "truncated": truncated}


@router.get("/mainframe/datasets/{dataset}/members/{member}")
def member_content(dataset: str, member: str):
    """One member's text. Read only; nothing is stored."""
    name, member, content = _call(zosmf.read_member, _call(zosmf.profile), dataset, member)
    return {"dataset": name, "member": member, "content": content}


@router.post("/projects/{project_id}/import-zosmf", response_model=ImportResponse, status_code=201,
             responses={200: {"model": ImportResponse, "description": "identical snapshot already exists"}})
def import_members(project_id: ProjectId, body: MainframeImport, response: Response):
    """Snapshot dataset members. Paths are <DATASET>/<MEMBER>.cbl or .cpy."""
    with db.connect() as c:
        store.get_project(c, project_id)
    connection = _call(zosmf.profile)
    records = _call(zosmf.fetch_sources, connection, [(s.dataset, s.members, s.kind) for s in body.sources],
                    body.resolve_copybooks)
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        snapshot, created = store.add_snapshot(c, project_id, records)
        store.add_origin(c, snapshot["id"], {
            "repository": connection.origin,
            "ref": ",".join(s.dataset.upper() for s in body.sources),
            "commit_sha": "", "subdirectory": "", "skipped_count": 0})  # datasets have no commit
        files = store.file_records(c, snapshot["id"])
    if not created:
        response.status_code = 200
    return {"snapshot": snapshot, "created": created, "files": files}
