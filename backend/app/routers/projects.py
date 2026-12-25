"""Projects, immutable source snapshots and dependency information (v2)."""
from typing import Annotated, Optional

from fastapi import APIRouter, Path, Query, Response
from pydantic import BaseModel, Field, field_validator

from .. import db
from ..errors import api_error
from ..pipeline.extraction import extract
from ..projects import store
from ..projects.dependencies import inventory, resolve_module, source_refs
from ..projects.ingest import ImportRejected, printable, validate_files

router = APIRouter(prefix="/api/projects", tags=["projects"])
ProjectId = Annotated[int, Path(ge=1, le=store.MAX_ID)]
SnapshotQuery = Annotated[Optional[int], Query(ge=1, le=store.MAX_ID, description="default: newest")]


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("name must not be empty")
        return v


class Project(BaseModel):
    id: int
    name: str
    description: str
    target_runtime: str
    created_at: str


class Snapshot(BaseModel):
    id: int
    project_id: int
    digest: str
    file_count: int
    total_bytes: int
    created_at: str


class ProjectRun(BaseModel):
    id: int
    name: str
    status: str
    snapshot_id: int
    module_path: str
    candidate_version: Optional[int] = None


class ProjectDetail(Project):
    snapshots: list[Snapshot]
    runs: list[ProjectRun]


class ImportFile(BaseModel):
    path: str
    content: str


class ImportRequest(BaseModel):
    files: list[ImportFile]


class FileInfo(BaseModel):
    path: str
    sha256: str
    size_bytes: int


class ImportResponse(BaseModel):
    snapshot: Snapshot
    created: bool  # false: this exact file set was already imported
    files: list[FileInfo]


class FileContent(FileInfo):
    snapshot_id: int
    content: str


@router.post("", response_model=Project, status_code=201)
def create_project(body: ProjectCreate):
    with db.connect() as c:
        cur = c.execute("INSERT INTO projects (name, description, created_at) VALUES (?, ?, ?)",
                        (body.name, body.description, db.now()))
        return store.get_project(c, cur.lastrowid)


@router.get("", response_model=list[Project])
def list_projects():
    with db.connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM projects ORDER BY id DESC")]


@router.get("/{project_id}", response_model=ProjectDetail)
def get_project(project_id: ProjectId):
    with db.connect() as c:
        project = store.get_project(c, project_id)
        project["snapshots"] = store.list_snapshots(c, project_id)
        project["runs"] = [dict(r) for r in c.execute(
            "SELECT id, name, status, snapshot_id, module_path, candidate_version FROM runs "
            "WHERE project_id = ? ORDER BY id DESC", (project_id,))]
        return project


@router.post("/{project_id}/import", response_model=ImportResponse, status_code=201,
             responses={200: {"model": ImportResponse, "description": "identical snapshot already exists"}})
def import_files(project_id: ProjectId, body: ImportRequest, response: Response):
    """Store an uploaded file set as an immutable snapshot. All files are accepted or none."""
    try:
        records = validate_files([(f.path, f.content) for f in body.files])
    except ImportRejected as e:
        raise api_error(422, "invalid_import", "the file set was rejected; nothing was stored", issues=e.issues)
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        snapshot, created = store.add_snapshot(c, project_id, records)
        files = store.file_records(c, snapshot["id"])
    if not created:
        response.status_code = 200
    return {"snapshot": snapshot, "created": created, "files": files}


@router.get("/{project_id}/files")
def list_files(project_id: ProjectId, snapshot_id: SnapshotQuery = None):
    with db.connect() as c:
        snapshot = store.get_snapshot(c, project_id, snapshot_id)
        records = store.file_records(c, snapshot["id"])
        contents = store.file_contents(c, snapshot["id"])
    details = {f["path"]: f for f in inventory(contents)["files"]}
    return {"project_id": project_id, "snapshot": snapshot, "files": [r | details[r["path"]] for r in records]}


@router.get("/{project_id}/files/content", response_model=FileContent)
def get_file(project_id: ProjectId, path: str, snapshot_id: SnapshotQuery = None):
    """One stored file. `path` is looked up in the database; the server filesystem is never read."""
    with db.connect() as c:
        snapshot = store.get_snapshot(c, project_id, snapshot_id)
        row = c.execute("SELECT * FROM snapshot_files WHERE snapshot_id = ? AND path = ?",
                        (snapshot["id"], path)).fetchone()
    if row is None:
        raise api_error(404, "file_not_found", "no such file in this snapshot", path=printable(path))
    return dict(row)


@router.get("/{project_id}/rules")
def get_rules(project_id: ProjectId, module_path: str, snapshot_id: SnapshotQuery = None):
    """Business rules parsed from one module with its copybooks expanded. Nothing is executed."""
    with db.connect() as c:
        snapshot = store.get_snapshot(c, project_id, snapshot_id)
        contents = store.file_contents(c, snapshot["id"])
    if module_path not in contents:
        raise api_error(404, "file_not_found", "no such file in this snapshot", path=printable(module_path))
    resolved = resolve_module(contents, module_path)
    report = extract(resolved["source"])
    for rule in report["rules"]:
        rule["source_refs"] = source_refs(resolved["source_map"], rule["lines"])
        if not resolved["supported"]:
            rule["contracts"] = []
    if not resolved["supported"]:
        report["limitations"] = ["No contract derived: the module has unsupported dependencies.",
                                 *report["limitations"]]
    return {"project_id": project_id, "snapshot_id": snapshot["id"], "module_path": module_path,
            "complete": resolved["supported"], "dependency_issues": resolved["issues"], **report}


@router.get("/{project_id}/dependencies")
def get_dependencies(project_id: ProjectId, snapshot_id: SnapshotQuery = None,
                     module_path: Optional[str] = None):
    """Dependency edges and unresolved references. With module_path, also whether that module can
    be modernized and why not."""
    with db.connect() as c:
        snapshot = store.get_snapshot(c, project_id, snapshot_id)
        contents = store.file_contents(c, snapshot["id"])
    result = {"project_id": project_id, "snapshot_id": snapshot["id"], **inventory(contents), "module": None}
    if module_path is not None:
        if module_path not in contents:
            raise api_error(404, "file_not_found", "no such file in this snapshot", path=printable(module_path))
        resolved = resolve_module(contents, module_path)
        result["module"] = {"path": module_path, "supported": resolved["supported"], "issues": resolved["issues"],
                            "used_files": resolved["used_files"], "source_map": resolved["source_map"]}
    return result
