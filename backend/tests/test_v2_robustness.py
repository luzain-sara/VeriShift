"""Regression tests for defects found by probing: unstorable JSON values, the root-path token bypass,
unbounded dependency analysis, cut-off remote responses and snapshot protection.
MOCKED Docker, fake Gemini and local fake servers: nothing here is real execution evidence."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import io
import json
import socket
import sqlite3
import threading
import time
import zipfile

from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from app import db, repair
from app.config import settings
from app.main import app
from app.projects import dependencies, git_source, graph, zosmf
from app.projects.net import read_limited
from app.routers import runs
from app.schemas import RunResultsUpdate
from tests.test_pipeline_runtime import CASES, api, create, gemini, wait  # noqa: F401  (fixtures)
from tests.test_v2_governance import GOOD, Repairer, mismatched, propose, sha  # noqa: F401
from tests.test_v2_zosmf import server  # noqa: F401  (fixture)

SURROGATE = "\ud800"
HEAD = "IDENTIFICATION DIVISION.\nPROGRAM-ID. MAIN.\nPROCEDURE DIVISION.\n"


def raw(client, method: str, url: str, body):
    return client.request(method, url, content=body if isinstance(body, bytes) else json.dumps(body).encode(),
                          headers={"content-type": "application/json"})


def code(response) -> str:
    return response.json()["detail"]["code"]


# ---------- values that could be stored but never returned ----------

@pytest.mark.parametrize("body", [
    {"name": "r", "cobol_source": "X", "test_cases": [{"id": "T", "stdin": SURROGATE}]},
    {"name": "r", "cobol_source": "X", "business_rules": [{"id": SURROGATE}]},
    {"name": "r", "cobol_source": "X", "business_rules": [{SURROGATE: 1}]},
    {"name": "r", "cobol_source": "X", "unsupported_constructs": [{"a": float("nan")}]},
    b'{"name": "r", "cobol_source": "X", "business_rules": [{"a": 1e999}]}',
    b'{"name": "r", "cobol_source": "\xed\xa0\x80"}',
    b'\xef\xbb\xbf{"name": "\\udfff", "cobol_source": "X"}',
    json.dumps({"name": "r", "cobol_source": "X"}).encode("utf-16"),
    json.dumps({"name": "r", "cobol_source": "X"}).encode("utf-16-le"),
])
def test_unstorable_values_are_refused_and_listings_keep_working(api, body):
    r = raw(api, "POST", "/api/runs", body)
    assert (r.status_code, code(r)) == (422, "invalid_body")
    assert api.get("/api/runs").json() == []


@pytest.mark.parametrize("url, body", [
    ("/api/projects", {"name": SURROGATE}),
    ("/api/projects", {"name": float("nan")}),
    ("/api/projects/1/checkpoints", {"name": SURROGATE, "created_by": "me"}),
    ("/api/runs/1/reviews", {"reviewer": SURROGATE, "decision": "reject"}),
    ("/api/runs/1/candidate", {"python_source": SURROGATE, "editor": "e"}),
    ("/api/execute", {"language": SURROGATE, "source": "x", "test_cases": [{"id": "T"}]}),
])
def test_other_write_routes_refuse_them_too(api, url, body):
    r = raw(api, "POST", url, body)
    assert (r.status_code, code(r)) == (422, "invalid_body")
    assert api.get("/api/projects").status_code == 200


def test_the_import_route_still_reports_bad_paths_per_file_and_nothing_else_slips_through(api):
    pid = api.post("/api/projects", json={"name": "p"}).json()["id"]
    url = f"/api/projects/{pid}/import"
    good = {"path": "a.cbl", "content": HEAD}
    r = raw(api, "POST", url, {"files": [good, {"path": f"c{SURROGATE}.cbl", "content": HEAD}]})
    assert (r.status_code, code(r)) == (422, "invalid_import")
    for body in ({"files": [{"content": SURROGATE}]}, {"files": [SURROGATE]}, {"files": SURROGATE},
                 {"files": [good | {"x": SURROGATE}]}, {"files": [good], SURROGATE: 1}):
        r = raw(api, "POST", url, body)
        assert (r.status_code, code(r)) == (422, "invalid_body"), body
    assert api.get(f"/api/projects/{pid}").json()["snapshots"] == []


def test_valid_unicode_and_malformed_json_behave_as_before(api):
    r = raw(api, "POST", "/api/projects", b'{"name": "\\ud83d\\ude00 \xc3\xa9"}')
    assert r.status_code == 201 and r.json()["name"] == "\U0001F600 \u00e9"
    assert raw(api, "POST", "/api/projects", b"{not json").status_code == 422
    assert raw(api, "POST", "/api/projects", b"[" * 100_000).status_code in (400, 422)


def test_pipeline_writes_are_checked_too(api):
    run = create(api, test_cases=None)
    with pytest.raises(Exception) as refused:
        runs.apply_update(run["id"], RunResultsUpdate(evidence={"note": SURROGATE}), internal=True)
    assert refused.value.status_code == 422
    assert api.get("/api/runs").status_code == 200


def test_a_model_answer_that_cannot_be_stored_fails_the_attempt(api, mismatched, monkeypatch):
    Repairer(monkeypatch, GOOD + f"# {SURROGATE}\n")
    assert propose(api, mismatched).status_code == 502
    [row] = api.get(f"/api/runs/{mismatched}/repair-proposals").json()
    assert row["status"] == "failed" and row["proposed_source"] is None


def test_an_unexpected_error_never_leaves_a_repair_generating(api, mismatched, monkeypatch):
    Repairer(monkeypatch)
    monkeypatch.setattr(repair, "_too_broad", lambda *a: 1 / 0)
    r = propose(api, mismatched)
    assert (r.status_code, code(r)) == (502, "repair_failed")
    [row] = api.get(f"/api/runs/{mismatched}/repair-proposals").json()
    assert row["status"] == "failed" and row["error_code"] == "ZeroDivisionError"


def test_test_proposals_accept_cases_patched_without_stdin(api):
    run = create(api, test_cases=None)
    assert api.patch(f"/api/runs/{run['id']}", json={"test_cases": [{"id": "T1"}]}).status_code == 200
    assert api.get(f"/api/runs/{run['id']}/test-proposals").status_code == 200


# ---------- access control ----------

@pytest.mark.parametrize("origin", ["http://[", "http://[::1"])
def test_a_malformed_origin_is_refused_not_a_crash(api, origin):
    local = TestClient(app, client=("127.0.0.1", 1), base_url="http://localhost")
    r = local.post("/api/projects", json={"name": "x"}, headers={"Origin": origin})
    assert (r.status_code, code(r)) == (403, "forbidden_origin")


@pytest.mark.parametrize("root", ["", "/proxy"])
def test_the_token_is_required_under_a_root_path(api, monkeypatch, root):
    """With `uvicorn --root-path /proxy`, the path the guard sees starts with /proxy."""
    monkeypatch.setattr(settings, "api_token", "t0ken")
    client = TestClient(app, root_path=root)
    prefix = root
    for path in {"/api/runs", f"{prefix}/api/runs", "/api/projects", "/API/runs", "//api/runs"}:
        assert client.get(path).status_code == 401, path
    assert client.get(f"{prefix}/api/health").status_code == 200
    assert client.get(f"{prefix}/openapi.json").status_code == 200
    assert client.get(f"{prefix}/api/runs", headers={"Authorization": "Bearer t0ken"}).status_code == 200


def test_a_non_ascii_token_can_be_used(api, monkeypatch):
    monkeypatch.setattr(settings, "api_token", "cl\u00e9")
    client = TestClient(app)
    assert client.get("/api/runs", headers={"Authorization": "Bearer cl\u00e9".encode("utf-8")}).status_code == 200
    assert client.get("/api/runs", headers={"Authorization": "Bearer cle"}).status_code == 401


# ---------- bounded analysis ----------

def test_ambiguous_references_are_listed_briefly():
    files = {f"d{i}/X.cpy": "    CONTINUE.\n" for i in range(50)}
    files["main.cbl"] = HEAD + "COPY X.\n"
    [edge] = dependencies.inventory(files)["edges"]
    assert edge["status"] == "ambiguous" and len(edge["to"]) == dependencies.MAX_CANDIDATES
    [issue] = [i for i in dependencies.resolve_module(files, "main.cbl")["issues"] if i["blocking"]]
    assert issue["message"].endswith("and 40 more")


def test_repeated_expansion_is_bounded():
    """25 KB that used to take over a minute and a gigabyte."""
    files = {"main.cbl": HEAD + "COPY C.\n" * 500, "C.cpy": "COPY Z.\n" * 2000}
    started = time.perf_counter()
    out = dependencies.resolve_module(files, "main.cbl")
    assert time.perf_counter() - started < 20
    assert not out["supported"] and out["source"] is None
    assert len(out["issues"]) == dependencies.MAX_ISSUES + 1
    assert out["issues"][-1]["code"] == "issues_truncated"
    assert {"context_budget", "missing_copybook"} <= set(out["blocking_codes"])
    assert out["visited_lines"] <= dependencies.MAX_VISITED_LINES + dependencies.MAX_DEPTH


def test_truncation_keeps_the_blocking_issues(monkeypatch):
    monkeypatch.setattr(dependencies, "MAX_ISSUES", 2)
    notes = [dependencies._issue("note", "a", n, "x", "m", blocking=False) for n in range(5)]
    kept = dependencies.cap_issues([*notes, dependencies._issue("missing_copybook", "a", 9, "Y", "m")])
    assert [i["code"] for i in kept] == ["missing_copybook", "note", "issues_truncated"]


def test_graph_and_dependency_responses_are_capped_but_complete_inside(api, monkeypatch):
    project = api.post("/api/projects", json={"name": "p"}).json()["id"]
    files = [{"path": "main.cbl", "content": HEAD + "COPY GONE.\nCOPY A.\nCOPY B.\n"},
             {"path": "A.cpy", "content": "    CONTINUE.\n"}, {"path": "B.cpy", "content": "    CONTINUE.\n"}]
    api.post(f"/api/projects/{project}/import", json={"files": files})
    monkeypatch.setattr("app.routers.projects.MAX_EDGES", 1)
    monkeypatch.setattr(graph, "MAX_EDGES", 1)
    for route in ("dependencies", "graph"):
        body = api.get(f"/api/projects/{project}/{route}").json()
        assert len(body["edges"]) == 1 and body["edges_total"] == 3
    assert body["unresolved_total"] == 1 and body["order_complete"] is False


def test_programs_beyond_the_graph_budget_are_not_called_supported(monkeypatch):
    files = {f"P{i}.cbl": f"IDENTIFICATION DIVISION.\nPROGRAM-ID. P{i}.\n" for i in range(3)}
    monkeypatch.setattr(graph, "MAX_GRAPH_LINES", 1)
    result = graph.build_graph(files)
    programs = [p for step in result["migration_order"] for p in step["programs"]]
    assert [p["supported"] for p in programs] == [True, False, False]
    assert programs[-1]["reasons"] == ["analysis_budget"]
    assert result["programs_not_analyzed"] == 2 and result["order_complete"] is False


# ---------- remote responses ----------

def serve_once(chunks: list[bytes], delay: float = 0.0) -> int:
    """A one-request HTTP server on localhost that sends exactly these bytes, then hangs up."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def run():
        connection, _ = listener.accept()
        connection.recv(65536)
        try:
            for chunk in chunks:
                connection.sendall(chunk)
                time.sleep(delay)
        except OSError:
            pass  # the client gave up
        connection.close()
        listener.close()

    threading.Thread(target=run, daemon=True).start()
    return listener.getsockname()[1]


TRUNCATED = b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n0123456789"


def response_for(port: int):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("GET", "/")
    return connection.getresponse()


def test_a_cut_off_body_is_an_error_not_a_short_file():
    with pytest.raises(http.client.IncompleteRead):
        read_limited(response_for(serve_once([TRUNCATED])), 1000, time.monotonic() + 5)


def test_a_complete_body_and_an_oversized_one():
    whole = b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\n0123456789"
    assert read_limited(response_for(serve_once([whole])), 1000, time.monotonic() + 5) == b"0123456789"
    assert len(read_limited(response_for(serve_once([whole])), 4, time.monotonic() + 5)) > 4


def test_a_trickling_server_does_not_outlast_the_deadline():
    head = b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n"
    response = response_for(serve_once([head] + [b"x"] * 50, delay=0.1))
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        read_limited(response, 2000, started + 0.5)
    assert time.monotonic() - started < 3


@pytest.mark.parametrize("payload", [TRUNCATED, b"garbage\r\n\r\n"])
def test_bad_remote_responses_are_structured_errors(api, server, monkeypatch, payload):
    def answer(*args, **kwargs):
        return response_for(serve_once([payload]))

    monkeypatch.setattr(zosmf, "open_url", answer)
    monkeypatch.setattr(git_source, "open_url", answer)
    r = api.get("/api/mainframe/datasets/IBMUSER.DEMO.CBL/members")
    assert (r.status_code, code(r)) == (502, "mainframe_error")
    project = api.post("/api/projects", json={"name": "p"}).json()["id"]
    r = api.post(f"/api/projects/{project}/import-git", json={"repository_url": "https://github.com/a/b"})
    assert (r.status_code, code(r)) == (502, "fetch_failed")
    assert api.get(f"/api/projects/{project}").json()["snapshots"] == []


def test_a_cut_off_member_is_never_imported(api, server, monkeypatch):
    project = api.post("/api/projects", json={"name": "z"}).json()["id"]
    monkeypatch.setattr(zosmf, "open_url", lambda request, ca: response_for(serve_once([TRUNCATED])))
    r = api.post(f"/api/projects/{project}/import-zosmf",
                 json={"sources": [{"dataset": "IBMUSER.DEMO.CBL", "members": ["MAIN"]}]})
    assert r.status_code == 502
    assert api.get(f"/api/projects/{project}").json()["snapshots"] == []


def test_truncated_mainframe_listings_are_reported_and_not_imported(api, server, monkeypatch):
    monkeypatch.setattr(zosmf, "MAX_LIST", 1)
    assert api.get("/api/mainframe/datasets/IBMUSER.DEMO.CBL/members").json()["truncated"] is True
    project = api.post("/api/projects", json={"name": "z"}).json()["id"]
    r = api.post(f"/api/projects/{project}/import-zosmf", json={"sources": [{"dataset": "IBMUSER.DEMO.CBL"}]})
    assert (r.status_code, code(r)) == (422, "invalid_import")
    assert api.get(f"/api/projects/{project}").json()["snapshots"] == []


@pytest.mark.parametrize("content", [None, "not a certificate\n"])
def test_an_unusable_ca_file_is_a_configuration_error(api, server, monkeypatch, tmp_path, content):
    path = tmp_path / "ca.pem"
    if content:
        path.write_text(content)
    monkeypatch.setattr(settings, "zosmf_ca_file", str(path))
    status = api.get("/api/mainframe/status").json()
    assert status["configured"] is False and "VERISHIFT_ZOSMF_CA_FILE" in status["problem"]
    assert str(tmp_path) not in status["problem"]
    assert code(api.post("/api/mainframe/test")) == "mainframe_not_configured" and not server.requests


def test_an_oversized_zip_listing_is_refused_before_it_is_loaded(monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for i in range(5):
            z.writestr(f"repo/{i}.cbl", "x")
        z.comment = b"0" * 40
    monkeypatch.setattr(git_source, "MAX_DIRECTORY_BYTES", 100)
    monkeypatch.setattr(git_source.zipfile, "ZipFile", lambda *a, **k: pytest.fail("listing was loaded"))
    with pytest.raises(git_source.GitImportError) as refused:
        git_source.read_archive(buffer.getvalue(), "HEAD")
    assert refused.value.code == "repository_too_large"


# ---------- snapshots and concurrent writers ----------

@pytest.mark.parametrize("statement", [
    "UPDATE snapshot_files SET content = 'x'", "DELETE FROM snapshot_files", "DELETE FROM snapshots",
])
def test_snapshots_cannot_be_changed_or_deleted(api, statement):
    project = api.post("/api/projects", json={"name": "p"}).json()["id"]
    api.post(f"/api/projects/{project}/import", json={"files": [{"path": "a.cbl", "content": HEAD}]})
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        with db.connect() as c:
            c.execute(statement)


def test_only_one_of_two_simultaneous_edits_wins(api):
    run = wait(api, create(api, python_source="print(1)\n")["id"])
    current = sha(api, run["id"])

    def edit(n):
        return api.post(f"/api/runs/{run['id']}/candidate",
                        json={"python_source": f"print({n})\n", "editor": "e",
                              "expected_candidate_sha256": current}).status_code

    with ThreadPoolExecutor(4) as pool:
        results = sorted(pool.map(edit, range(2, 6)))
    assert results.count(200) == 1 and set(results) <= {200, 409}
