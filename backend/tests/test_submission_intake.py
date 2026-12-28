"""The optional, client-reported submission origin on POST /api/runs, and the multi-file intake
it travels with. Nothing is executed here."""
import pytest
from fastapi.testclient import TestClient

from app.main import app

MAIN = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. MAIN.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       COPY ONE.
       COPY TWO.
       COPY THREE.
       PROCEDURE DIVISION.
           DISPLAY W-ONE W-TWO W-THREE.
           STOP RUN.
"""
BOOKS = {f"books/{name}.cpy": f"       01 W-{name} PIC 9 VALUE {n}.\n"
         for n, name in enumerate(("ONE", "TWO", "THREE"), 1)}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.settings.db_path", tmp_path / "t.db")
    with TestClient(app) as c:
        yield c


def _project(client, files):
    project = client.post("/api/projects", json={"name": "p"}).json()["id"]
    done = client.post(f"/api/projects/{project}/import",
                       json={"files": [{"path": k, "content": v} for k, v in files.items()]})
    assert done.status_code == 201, done.text
    return project, done.json()["snapshot"]["id"]


def _run(client, project, snapshot, **extra):
    return client.post("/api/runs", json={"name": "r", "project_id": project, "snapshot_id": snapshot,
                                          "module_path": "MAIN.cbl", "python_source": "print(123)", **extra})


def test_main_and_three_copybooks_reach_the_run_with_origin_and_provenance(client):
    created = _run(client, *_project(client, {"MAIN.cbl": MAIN, **BOOKS}), submitted_from="vscode")
    assert created.status_code == 201, created.text
    run = client.get(f"/api/runs/{created.json()['id']}").json()
    assert run["submitted_from"] == "vscode"
    assert all(f"W-{n} PIC 9" in run["cobol_source"] for n in ("ONE", "TWO", "THREE"))
    assert {f["path"] for f in run["source_files"] if f["language"] == "cobol"} == {"MAIN.cbl", *BOOKS}
    versions = client.get(f"/api/runs/{run['id']}/versions").json()["versions"]
    assert [v["origin"] for v in versions] == ["supplied"]


def test_origin_is_optional_and_restricted(client):
    project, snapshot = _project(client, {"MAIN.cbl": MAIN, **BOOKS})
    assert "submitted_from" not in _run(client, project, snapshot).json()
    assert _run(client, project, snapshot, submitted_from="somewhere").status_code == 422


def test_a_missing_copybook_is_named_and_no_run_is_created(client):
    project, snapshot = _project(client, {"MAIN.cbl": MAIN, "books/ONE.cpy": BOOKS["books/ONE.cpy"]})
    refused = _run(client, project, snapshot)
    assert refused.status_code == 422
    assert "TWO" in refused.text and "THREE" in refused.text
    assert client.get("/api/runs").json() == []
