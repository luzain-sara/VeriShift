"""Optional z/OSMF connector routes. Without a server-side profile they answer 503 and nothing else
in the API is affected."""
import base64
import json
import time
from typing import Literal, Optional

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from .. import db
from ..errors import api_error
from ..projects import store, zosmf
from ..projects.ingest import MAX_FILES, MAX_TOTAL_BYTES, ImportRejected
from .projects import ImportResponse, ProjectId, Snapshot

router = APIRouter(prefix="/api", tags=["mainframe"])


class DatasetSelection(BaseModel):
    dataset: str = Field(..., max_length=44)
    members: Optional[list[str]] = Field(default=None, max_length=MAX_FILES, description="default: all members")
    kind: Literal["program", "copybook", "data"] = "program"
    mode: Literal["record", "binary"] = Field(default="record", description='kind "data" only')
    encoding: Optional[str] = Field(default=None, pattern=r"^IBM-[0-9]{2,5}$",
                                    description='kind "data" only: declared source code page')


class MainframeImport(BaseModel):
    sources: list[DatasetSelection] = Field(..., min_length=1, max_length=20)
    resolve_copybooks: bool = Field(default=False, description="fetch only the copybooks the programs COPY, "
                                    "searching the copybook sources in order")


EXECUTION_NOTE = ("preserved as bytes; the workflow runner reads UTF-8 text only and does not use this artifact")


class ZosmfImportResponse(ImportResponse):
    snapshot: Optional[Snapshot] = None  # null: only data sources
    data_artifacts: list[dict] = []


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
    details, truncated = _call(zosmf.dataset_details, _call(zosmf.profile))
    return {"datasets": [d["name"] for d in details], "truncated": truncated, "details": details}


@router.get("/mainframe/datasets/{dataset}/members")
def members(dataset: str):
    names, truncated = _call(zosmf.list_members, _call(zosmf.profile), dataset)
    return {"dataset": dataset.upper(), "members": names, "truncated": truncated}


@router.get("/mainframe/datasets/{dataset}/members/{member}")
def member_content(dataset: str, member: str):
    """One member's text. Read only; nothing is stored."""
    name, member, content = _call(zosmf.read_member, _call(zosmf.profile), dataset, member)
    return {"dataset": name, "member": member, "content": content}


Mode = Literal["record", "binary", "text"]
Encoding = Query(default=None, pattern=r"^IBM-[0-9]{2,5}$", description="declared source code page")


def _content(dataset: str, member: Optional[str], mode: str, encoding: Optional[str]) -> dict:
    metadata, data, lengths = _call(zosmf.read_content, _call(zosmf.profile), dataset, member, mode, encoding)
    if mode == "text":
        try:
            content = zosmf.as_text(data.decode("utf-8"))
        except (UnicodeDecodeError, zosmf.MainframeError):
            raise api_error(422, "not_text", "the content is not text")
    else:
        content = base64.b64encode(data).decode("ascii")
    return {**metadata, "content_encoding": "utf-8" if mode == "text" else "base64", "content": content,
            "record_lengths": lengths}


@router.get("/mainframe/datasets/{dataset}/content")
def dataset_content(dataset: str, mode: Mode = "record", encoding: Optional[str] = Encoding):
    """A sequential dataset. Read only; nothing is stored."""
    return _content(dataset, None, mode, encoding)


@router.get("/mainframe/datasets/{dataset}/members/{member}/content")
def member_record_content(dataset: str, member: str, mode: Mode = "record", encoding: Optional[str] = Encoding):
    """One member of a partitioned dataset, byte for byte. Read only; nothing is stored."""
    return _content(dataset, member, mode, encoding)


@router.get("/projects/{project_id}/data-artifacts")
def data_artifacts(project_id: ProjectId):
    with db.connect() as c:
        store.get_project(c, project_id)
        return [_artifact(row) for row in store.list_data_artifacts(c, project_id)]


@router.get("/projects/{project_id}/data-artifacts/{artifact_id}")
def data_artifact(project_id: ProjectId, artifact_id: int):
    with db.connect() as c:
        store.get_project(c, project_id)
        row = store.get_data_artifact(c, project_id, artifact_id)
    if row is None:
        raise api_error(404, "artifact_not_found", "data artifact not found in this project")
    lengths = row["record_lengths"]
    return {**_artifact(row), "content_encoding": "base64",
            "content": base64.b64encode(row["content"]).decode("ascii"),
            "record_lengths": json.loads(lengths) if lengths else None}


def _artifact(row: dict) -> dict:
    return {**{k: v for k, v in row.items() if k not in ("content", "record_lengths", "project_id")},
            "execution_supported": False, "execution_note": EXECUTION_NOTE}


def _fetch_data(connection, selections: list) -> list[dict]:
    """Every data source, fetched before anything is stored."""
    deadline = time.monotonic() + zosmf.IMPORT_SECONDS
    records, total = [], 0
    for selection in selections:
        attributes = zosmf.describe(connection, selection.dataset, deadline)
        members = selection.members
        if attributes["organization"] == "partitioned":
            if members is None:
                members, truncated = zosmf.list_members(connection, selection.dataset, deadline)
                if truncated:
                    raise ImportRejected([{"path": None, "reason": "the member list was cut off; "
                                                                   "name the members needed"}])
        elif attributes["organization"] == "sequential" and members is not None:
            raise ImportRejected([{"path": None, "reason": "a sequential dataset has no members"}])
        if members is not None and not members:
            raise ImportRejected([{"path": None, "reason": "no members to import"}])
        for member in members if members is not None else [None]:
            if len(records) >= MAX_FILES:
                raise ImportRejected([{"path": None, "reason": f"more than {MAX_FILES} data items"}])
            metadata, data, lengths = zosmf.read_content(connection, selection.dataset, member, selection.mode,
                                                         selection.encoding, deadline, attributes)
            total += len(data)
            if total > MAX_TOTAL_BYTES:
                raise ImportRejected([{"path": None, "reason": f"data exceeds {MAX_TOTAL_BYTES} bytes in total"}])
            # Both names passed the dataset and member patterns, so the path cannot leave data/.
            path = "/".join(filter(None, ("data", metadata["dataset"], metadata["member"]))) + ".bin"
            records.append({**metadata, "path": path, "content": data,
                            "record_lengths": json.dumps(lengths) if lengths is not None else None})
    return records


@router.post("/projects/{project_id}/import-zosmf", response_model=ZosmfImportResponse, status_code=201,
             responses={200: {"model": ZosmfImportResponse, "description": "identical snapshot already exists"}})
def import_members(project_id: ProjectId, body: MainframeImport, response: Response):
    """Snapshot program and copybook members (<DATASET>/<MEMBER>.cbl or .cpy), and preserve kind "data"
    sources byte for byte as project data artifacts. All or nothing."""
    with db.connect() as c:
        store.get_project(c, project_id)
    connection = _call(zosmf.profile)
    sources = [s for s in body.sources if s.kind != "data"]
    records = _call(zosmf.fetch_sources, connection, [(s.dataset, s.members, s.kind) for s in sources],
                    body.resolve_copybooks) if sources else []
    data = _call(_fetch_data, connection, [s for s in body.sources if s.kind == "data"])
    snapshot, created, files, artifacts = None, False, [], []
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if records:
            snapshot, created = store.add_snapshot(c, project_id, records)
            store.add_origin(c, snapshot["id"], {
                "repository": connection.origin,
                "ref": ",".join(s.dataset.upper() for s in sources),
                "commit_sha": "", "subdirectory": "", "skipped_count": 0})  # datasets have no commit
            files = store.file_records(c, snapshot["id"])
        for record in data:
            row, new = store.add_data_artifact(c, project_id, record)
            created |= new
            artifacts.append(_artifact(row))
    if not created:
        response.status_code = 200
    return {"snapshot": snapshot, "created": created, "files": files, "data_artifacts": artifacts}
