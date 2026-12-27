"""Projects, snapshots, ingestion limits, dependency resolution and project runs.
No execution: SQLite and API only."""
import json
import sqlite3
import threading
from pathlib import Path

import pytest

from app import db
from app.config import settings
from app.projects import ingest
from app.projects.dependencies import inventory, resolve_module, scan, source_refs
from app.projects.ingest import ImportRejected, validate_files

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "samples" / "v2" / "loan_project"
PROGRAM = "IDENTIFICATION DIVISION.\nPROGRAM-ID. MAIN.\nPROCEDURE DIVISION.\n    STOP RUN.\n"


def sample_files() -> list[dict]:
    return [{"path": p.relative_to(SAMPLE).as_posix(), "content": p.read_text(encoding="utf-8")}
            for p in sorted(SAMPLE.rglob("*")) if p.is_file()]


def new_project(client, files=None) -> tuple[int, int]:
    project = client.post("/api/projects", json={"name": "loans"}).json()["id"]
    r = client.post(f"/api/projects/{project}/import", json={"files": files or sample_files()})
    assert r.status_code == 201, r.text
    return project, r.json()["snapshot"]["id"]


def program(body: str, name: str = "MAIN") -> str:
    return f"IDENTIFICATION DIVISION.\nPROGRAM-ID. {name}.\nPROCEDURE DIVISION.\n{body}\n    STOP RUN.\n"


# ---------- ingestion ----------

@pytest.mark.parametrize("path", [
    "../x.cbl", "a/../../x.cbl", "/etc/x.cbl", "C:/x.cbl", "c:x.cbl", "\\\\host\\share\\x.cbl", "..\\x.cbl",
    "a//x.cbl", "CON.cbl", "a/nul.cpy", "x.cbl:stream", "x?.cbl", "a./x.cbl", " x.cbl", "x\x00.cbl", "x\ud800.cbl"])
def test_unsafe_paths_are_rejected(path):
    with pytest.raises(ImportRejected):
        validate_files([(path, PROGRAM)])


@pytest.mark.parametrize("content", ["", "  \n", "A\x00B", "A\x1bB", "\ud800"])
def test_binary_and_empty_content_is_rejected(content):
    with pytest.raises(ImportRejected):
        validate_files([("x.cbl", content)])


@pytest.mark.parametrize("files", [
    [("a.cbl", PROGRAM), ("A.CBL", PROGRAM)],
    [("d/a.cbl", PROGRAM), ("d\\a.cbl", PROGRAM)],
    [("./a.cbl", PROGRAM), ("a.cbl", PROGRAM)],
    [("a.cpy", "X."), ("a.cpy/b.cbl", PROGRAM)],
    [("run.sh", "echo hi")],
    [],
])
def test_duplicates_conflicts_and_unhandled_types_are_rejected(files):
    with pytest.raises(ImportRejected):
        validate_files(files)


def test_import_limits(monkeypatch):
    monkeypatch.setattr(ingest, "MAX_FILE_BYTES", 10)
    with pytest.raises(ImportRejected):
        validate_files([("a.cbl", "x" * 11)])
    monkeypatch.setattr(ingest, "MAX_TOTAL_BYTES", 12)
    with pytest.raises(ImportRejected):
        validate_files([("a.cbl", "x" * 8), ("b.cbl", "y" * 8)])
    monkeypatch.setattr(ingest, "MAX_FILES", 1)
    with pytest.raises(ImportRejected):
        validate_files([("a.cbl", "x"), ("b.cbl", "y")])


def test_one_bad_file_stores_nothing(client):
    pid = client.post("/api/projects", json={"name": "p"}).json()["id"]
    body = {"files": [{"path": "a.cbl", "content": PROGRAM}, {"path": "../b.cbl", "content": PROGRAM},
                      {"path": "c\ud800.cbl", "content": PROGRAM}]}
    # json.dumps escapes the lone surrogate, as a hostile client could.
    r = client.post(f"/api/projects/{pid}/import", content=json.dumps(body),
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_import"
    assert len(r.json()["detail"]["issues"]) == 2
    assert client.get(f"/api/projects/{pid}").json()["snapshots"] == []


# ---------- snapshots ----------

def test_snapshot_is_idempotent_immutable_and_survives_restart(client):
    pid, sid = new_project(client)
    again = client.post(f"/api/projects/{pid}/import", json={"files": list(reversed(sample_files()))})
    assert again.status_code == 200 and again.json()["created"] is False and again.json()["snapshot"]["id"] == sid
    changed = sample_files()
    changed[0]["content"] += "*> v2\n"
    second = client.post(f"/api/projects/{pid}/import", json={"files": changed}).json()
    assert second["created"] and second["snapshot"]["id"] != sid

    with pytest.raises(sqlite3.IntegrityError), db.connect() as c:
        c.execute("UPDATE snapshot_files SET content = 'x'")
    db.init_db()  # a restart

    listing = client.get(f"/api/projects/{pid}/files", params={"snapshot_id": sid}).json()
    assert [f["path"] for f in listing["files"]] == sorted(f["path"] for f in sample_files())
    original = next(f for f in sample_files() if f["path"] == "LOANMAIN.cbl")
    stored = client.get(f"/api/projects/{pid}/files/content",
                        params={"path": "LOANMAIN.cbl", "snapshot_id": sid}).json()
    assert stored["content"] == original["content"]
    assert client.get(f"/api/projects/{pid}/files").json()["snapshot"]["id"] == second["snapshot"]["id"]


def test_concurrent_identical_imports_make_one_snapshot(client):
    pid = client.post("/api/projects", json={"name": "p"}).json()["id"]
    results = []
    threads = [threading.Thread(target=lambda: results.append(
        client.post(f"/api/projects/{pid}/import", json={"files": sample_files()}).status_code)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [200, 200, 200, 201]


def test_snapshots_are_scoped_to_their_project(client):
    pid, sid = new_project(client)
    other = client.post("/api/projects", json={"name": "other"}).json()["id"]
    r = client.get(f"/api/projects/{other}/files", params={"snapshot_id": sid})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "snapshot_not_found"
    assert client.get("/api/projects/999").json()["detail"]["code"] == "project_not_found"
    r = client.get(f"/api/projects/{pid}/files/content", params={"path": "../../etc/passwd"})
    assert r.status_code == 404


# ---------- dependencies ----------

def test_sample_expands_to_the_original_program_with_file_provenance():
    files = {f["path"]: f["content"] for f in sample_files()}
    out = resolve_module(files, "LOANMAIN.cbl")
    original = (ROOT / "samples" / "loan_processing.cob").read_text(encoding="utf-8-sig").splitlines()
    assert out["supported"] and out["issues"] == [] and out["source"].splitlines() == original
    days_rule = next(i for i, line in enumerate(original, 1) if "WS-DAYS-OVERDUE > 30" in line)
    [ref] = source_refs(out["source_map"], [days_rule])
    assert ref["path"] == "copybooks/CALC-LOAN.cpy"
    assert "> 30" in files[ref["path"]].splitlines()[ref["start_line"] - 1]
    assert source_refs(out["source_map"], [10_000]) == []


def test_module_without_copy_is_byte_identical():
    source = PROGRAM.replace("\n", "\r\n")
    assert resolve_module({"a.cbl": source}, "a.cbl")["source"] == source


@pytest.mark.parametrize("extra, body, code", [
    ({}, "    COPY NOPE.", "missing_copybook"),
    ({"a/DUP.cpy": "    CONTINUE.\n", "b/DUP.cpy": "    CONTINUE.\n"}, "    COPY DUP.", "ambiguous_copybook"),
    ({"R.cpy": "    CONTINUE.\n"}, "    COPY R REPLACING ==A== BY ==B==.", "unsupported_copybook"),
    ({"R.cpy": "    CONTINUE.\n"}, "    MOVE 1 TO X. COPY R.", "unsupported_copybook"),
    ({"A.cpy": "COPY B.\n", "B.cpy": "COPY A.\n"}, "COPY A.", "copy_cycle"),
    ({}, "    CALL WS-PROGRAM.", "dynamic_call"),
    ({}, "    CALL \"MISSING\".", "external_call"),
    ({"sub.cbl": program("    CONTINUE.", "SUB")}, "    CALL\n        \"sub\".", "call_case_mismatch"),
    ({}, "    EXEC SQL SELECT 1 END-EXEC.", "unsupported_construct"),
    ({"F.cpy": "      * fixed comment\n"}, "COPY F.", "format_mismatch"),
])
def test_unresolved_or_unsupported_dependencies_block(extra, body, code):
    out = resolve_module({"main.cbl": program(body), **extra}, "main.cbl")
    assert not out["supported"] and out["source"] is None and code in {i["code"] for i in out["issues"]}


def test_comments_and_literals_are_not_dependencies():
    body = '    *> COPY NOPE.\n    DISPLAY "CALL X COPY Y."\n    CONTINUE. *> CALL Z'
    out = resolve_module({"main.cbl": program(body)}, "main.cbl")
    assert out["supported"]
    fixed = scan("000100* COPY NOPE.\n000200     COPY REAL.\n")
    assert fixed.source_format == "fixed" and [c[0] for c in fixed.copies] == ["REAL"]


def test_inventory_marks_edges_and_entry_points():
    files = {"main.cbl": program('    CALL "SUB".\n'), "sub.cbl": program("    CONTINUE.", "SUB")}
    result = inventory(files)
    assert {f["path"]: f["entry_point"] for f in result["files"]} == {"main.cbl": True, "sub.cbl": False}
    assert result["edges"] == [{"kind": "call", "from": "main.cbl", "line": 4, "name": "SUB",
                                "status": "resolved", "to": ["sub.cbl"]}]


def test_oversized_expansion_is_refused_not_truncated(monkeypatch):
    from app.projects import dependencies
    monkeypatch.setattr(dependencies, "MAX_RESOLVED_CHARS", 50)
    out = resolve_module({"m.cbl": program("COPY BIG."), "BIG.cpy": "    CONTINUE.\n" * 20}, "m.cbl")
    assert out["source"] is None and "context_budget" in {i["code"] for i in out["issues"]}


def test_dependency_endpoint_reports_module_support(client):
    pid, _ = new_project(client)
    r = client.get(f"/api/projects/{pid}/dependencies", params={"module_path": "LOANMAIN.cbl"}).json()
    assert r["module"]["supported"] and len(r["module"]["used_files"]) == 4
    assert [e["status"] for e in r["edges"]] == ["resolved"] * 3 and r["issues"] == []


# ---------- project runs ----------

def test_project_run_uses_the_snapshot_source(client):
    pid, sid = new_project(client)
    body = {"name": "r", "project_id": pid, "snapshot_id": sid, "module_path": "LOANMAIN.cbl"}
    r = client.post("/api/runs", json=body)
    assert r.status_code == 201, r.text
    run = r.json()
    assert (run["project_id"], run["snapshot_id"], run["module_path"]) == (pid, sid, "LOANMAIN.cbl")
    original = (ROOT / "samples" / "loan_processing.cob").read_text(encoding="utf-8-sig")
    assert run["cobol_source"].splitlines() == original.splitlines() and run["source_map"]
    assert client.get(f"/api/projects/{pid}").json()["runs"][0]["id"] == run["id"]
    export = client.get(f"/api/runs/{run['id']}/export").json()
    project = export["provenance"]["project"]
    assert project["snapshot_id"] == sid and len(project["files"]) == 4
    assert export["provenance"]["execution"]["status"] == "not_run"


def test_blocked_module_creates_no_run(client):
    pid, sid = new_project(client, [{"path": "m.cbl", "content": program("    COPY GONE.")}])
    r = client.post("/api/runs", json={"name": "r", "project_id": pid, "snapshot_id": sid, "module_path": "m.cbl"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "unsupported_dependency"
    assert r.json()["detail"]["issues"][0]["code"] == "missing_copybook"
    assert client.get("/api/runs").json() == []


@pytest.mark.parametrize("body", [
    {"name": "r"},
    {"name": "r", "project_id": 1},
    {"name": "r", "cobol_source": "X", "project_id": 1, "snapshot_id": 1, "module_path": "a.cbl"},
])
def test_run_needs_exactly_one_source(client, body):
    assert client.post("/api/runs", json=body).status_code == 422


def test_single_source_runs_serialize_as_in_v1(client):
    run = client.post("/api/runs", json={"name": "v1", "cobol_source": "X", "python_source": "p=1\n"}).json()
    for key in ("project_id", "snapshot_id", "module_path", "source_map", "candidate_version"):
        assert key not in run and key not in client.get("/api/runs").json()[0]
    assert client.get(f"/api/runs/{run['id']}/export").json()["provenance"]["project"] is None


# ---------- migration ----------

def test_v1_database_gains_v2_tables_without_data_loss(tmp_path, monkeypatch):
    path = tmp_path / "v1.db"
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA)
    db.migrate(old)
    old.execute("INSERT INTO runs (name, cobol_source, python_source, created_at) VALUES ('old','X','a=1\n','2026-01-01T00:00:00+00:00')")
    old.execute("INSERT INTO reviews (run_id, reviewer, decision, created_at) VALUES (1, 'r', 'reject', '2026-01-01T00:00:00+00:00')")
    old.commit()
    old.close()
    monkeypatch.setattr(settings, "db_path", path)
    db.init_db()
    db.init_db()
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as client:
        export = client.get("/api/runs/1/export").json()
        assert export["latest_human_decision"] == "reject" and export["reviews"][0]["candidate_sha256"] is None
        client.post("/api/runs/1/candidate", json={"python_source": "a=2\n", "editor": "e"})
        versions = client.get("/api/runs/1/versions").json()
    assert [(v["version"], v["origin"], v["python_source"]) for v in versions["versions"]] == \
        [(1, "earlier", "a=1\n"), (2, "edit", "a=2\n")]
    assert versions["current_version"] == 2


def test_copy_fan_out_without_text_is_bounded():
    files = {f"L{i}.cpy": f"COPY L{i + 1}.\n" * 50 for i in range(8)}
    files["L8.cpy"] = "*> nothing\n"
    files["m.cbl"] = program("COPY L0.")
    out = resolve_module(files, "m.cbl")
    assert out["source"] is None and "context_budget" in {i["code"] for i in out["issues"]}


def test_indented_free_format_comment_is_not_taken_for_fixed_format():
    assert scan("      *> a note\n" + PROGRAM).source_format == "free"


def test_export_tolerates_free_form_legacy_rules(client):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X",
                                         "business_rules": [{"id": {"a": 1}, "cobol_lines": "1-2"}]}).json()["id"]
    [rule] = client.get(f"/api/runs/{rid}/export").json()["provenance"]["rules"]
    assert rule["rule_id"] is None and rule["reference_status"] == "invalid_or_missing"
