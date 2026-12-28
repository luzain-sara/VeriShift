"""Sequential and record-level retrieval against the fake z/OSMF. No mainframe is contacted."""
import base64
import hashlib
import sqlite3
import ssl
import urllib.error

import pytest

from app import db
from app.config import settings
from app.projects import zosmf
from tests.test_pipeline_runtime import api, gemini  # noqa: F401  (fixtures)
from tests.test_v2_zosmf import SECRET, code, server  # noqa: F401

DATA = "IBMUSER.DEMO.DATA"
# EBCDIC letters and blanks, NUL, CR, LF, packed decimal: none of it may change
RECORDS = [bytes.fromhex("c1c240400d0a0012345c4040"), b"\x40" * 12]
FRAMED = b"".join(len(r).to_bytes(4, "big") + r for r in RECORDS)
URL = f"/api/mainframe/datasets/{DATA}/content"


@pytest.fixture
def data(server):
    server.sequential = {DATA: ("FB", 12, RECORDS)}
    server.organizations = {}
    server.records = {}
    return server


def decoded(body: dict) -> bytes:
    return base64.b64decode(body["content"], validate=True)


def test_listing_metadata_and_unavailable_attributes(api, data):
    data.organizations = {"IBMUSER.DEMO.OLD": {"dsorg": "?", "lrecl": "?"},
                          "IBMUSER.DEMO.VSAM": {"dsorg": "VS"}}
    body = api.get("/api/mainframe/datasets").json()
    details = {d["name"]: d for d in body["details"]}
    assert list(details) == body["datasets"] and "SYS1.SECRET" not in details
    assert details[DATA] == {"name": DATA, "dsorg": "PS", "recfm": "FB", "lrecl": 12, "organization": "sequential"}
    assert details["IBMUSER.DEMO.CBL"]["organization"] == "partitioned"
    assert details["IBMUSER.DEMO.VSAM"]["organization"] == "unsupported"
    assert details["IBMUSER.DEMO.OLD"] == {"name": "IBMUSER.DEMO.OLD", "dsorg": None, "recfm": None, "lrecl": None,
                                           "organization": "unknown"}
    before = len(data.requests)
    for name in ("IBMUSER.DEMO.OLD", "IBMUSER.DEMO.VSAM"):
        assert code(api.get(f"/api/mainframe/datasets/{name}/content")) == "unsupported_dataset_organization"
    assert len(data.requests) == before + 2  # the listings only: no content was asked for


def test_sequential_bytes_and_record_boundaries_are_exact(api, data):
    body = api.get(URL).json()
    assert decoded(body) == b"".join(RECORDS) and body["record_lengths"] == [12, 12]
    assert body["byte_length"] == 24 and body["sha256"] == hashlib.sha256(b"".join(RECORDS)).hexdigest()
    assert body["framed_sha256"] == hashlib.sha256(FRAMED).hexdigest()
    assert (body["source_encoding"], body["encoding_provenance"], body["lossless"]) == (None, "unknown", True)
    binary = api.get(URL, params={"mode": "binary", "encoding": "IBM-037"}).json()
    assert decoded(binary) == b"".join(RECORDS) and binary["record_lengths"] is None
    assert (binary["source_encoding"], binary["encoding_provenance"]) == ("IBM-037", "declared")
    assert all(r.get_method() == "GET" and r.data is None for r in data.requests)
    assert data.requests[-1].get_header("X-ibm-migrated-recall") == "error"


def test_member_records_and_the_older_text_route(api, data):
    data.records = {("IBMUSER.DEMO.CBL", "MAIN"): [b"A   ", b"    "]}
    body = api.get("/api/mainframe/datasets/IBMUSER.DEMO.CBL/members/MAIN/content").json()
    assert decoded(body) == b"A       " and body["record_lengths"] == [4, 4] and body["member"] == "MAIN"
    old = api.get("/api/mainframe/datasets/IBMUSER.DEMO.CBL/members/MAIN").json()
    assert set(old) == {"dataset", "member", "content"} and old["content"].startswith("IDENTIFICATION")
    text = api.get("/api/mainframe/datasets/IBMUSER.DEMO.CBL/members/MAIN/content", params={"mode": "text"}).json()
    assert (text["content"], text["content_encoding"], text["lossless"]) == (old["content"], "utf-8", False)
    assert (text["source_encoding"], text["encoding_provenance"]) == ("IBM-1047", "assumed")


def test_refusals(api, data):
    assert code(api.get("/api/mainframe/datasets/SYS1.SECRET/content")) == "dataset_not_allowed"
    assert code(api.get("/api/mainframe/datasets/IBMUSER.DEMO.NONE/content")) == "mainframe_not_found"
    assert code(api.get("/api/mainframe/datasets/bad..name/content")) == "invalid_dataset"
    assert code(api.get(f"/api/mainframe/datasets/IBMUSER.DEMO.CBL/members/A.B/content")) == "invalid_member"
    assert api.get(URL, params={"mode": "ascii"}).status_code == 422
    assert api.get(URL, params={"encoding": "UTF-8"}).status_code == 422
    assert code(api.get(f"/api/mainframe/datasets/{DATA}/members/X/content")) == "unsupported_dataset_organization"
    data.sequential = {DATA: ("U", 0, RECORDS)}
    assert code(api.get(URL)) == "unsupported_record_format"
    assert decoded(api.get(URL, params={"mode": "binary"}).json()) == b"".join(RECORDS)


def test_size_limits_and_a_broken_record_stream(api, data, monkeypatch):
    monkeypatch.setattr(zosmf, "MAX_FILE_BYTES", 23)
    for mode in ("record", "binary"):
        assert code(api.get(URL, params={"mode": mode})) == "mainframe_response_too_large"
    with pytest.raises(zosmf.MainframeError):
        zosmf._records(FRAMED[:-1])
    with pytest.raises(zosmf.MainframeError):
        zosmf._records(b"\0\0")


def test_data_import_preserves_the_bytes_and_says_it_cannot_run_them(api, data):
    project = api.post("/api/projects", json={"name": "d"}).json()["id"]
    url = f"/api/projects/{project}/import-zosmf"
    request = {"sources": [{"dataset": DATA, "kind": "data", "encoding": "IBM-037"}]}
    first = api.post(url, json=request)
    assert first.status_code == 201 and first.json()["snapshot"] is None
    artifact = first.json()["data_artifacts"][0]
    assert artifact["path"] == f"data/{DATA}.bin" and artifact["execution_supported"] is False
    assert api.post(url, json=request).status_code == 200
    stored = api.get(f"/api/projects/{project}/data-artifacts/{artifact['id']}").json()
    assert decoded(stored) == b"".join(RECORDS) and stored["record_lengths"] == [12, 12]
    assert stored["sha256"] == hashlib.sha256(b"".join(RECORDS)).hexdigest()
    assert len(api.get(f"/api/projects/{project}/data-artifacts").json()) == 1
    other = api.post("/api/projects", json={"name": "e"}).json()["id"]
    assert code(api.get(f"/api/projects/{other}/data-artifacts/{artifact['id']}")) == "artifact_not_found"


def test_mixed_import_is_all_or_nothing(api, data):
    project = api.post("/api/projects", json={"name": "d"}).json()["id"]
    url = f"/api/projects/{project}/import-zosmf"
    source = {"dataset": "IBMUSER.DEMO.CBL"}
    failed = api.post(url, json={"sources": [source, {"dataset": DATA, "members": ["X"], "kind": "data"}]})
    assert code(failed) == "invalid_import"
    assert api.get(f"/api/projects/{project}/data-artifacts").json() == []
    assert code(api.get(f"/api/projects/{project}/files")) == "snapshot_not_found"
    done = api.post(url, json={"sources": [source, {"dataset": DATA, "kind": "data"}]}).json()
    assert [f["path"] for f in done["files"]] == ["IBMUSER.DEMO.CBL/MAIN.cbl"] and len(done["data_artifacts"]) == 1


@pytest.mark.parametrize("failure, expected", [
    (urllib.error.HTTPError("u", 401, "no", {}, None), (502, "mainframe_auth_failed")),
    (urllib.error.URLError(ssl.SSLError("untrusted")), (502, "mainframe_tls_failed")),
    (urllib.error.URLError("refused"), (502, "mainframe_unreachable")),
    (TimeoutError(), (504, "mainframe_timeout")),
])
def test_content_routes_report_connection_failures(api, data, failure, expected):
    data.error = failure
    for url in (URL, "/api/mainframe/datasets/IBMUSER.DEMO.CBL/members/MAIN/content"):
        response = api.get(url)
        assert (response.status_code, code(response)) == expected and SECRET not in response.text


def test_a_missing_member_is_404(api, data, monkeypatch):
    opened = data.open

    def missing(request, ca_file):
        if "(NOPE)" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 404, "no", {}, None)
        return opened(request, ca_file)

    monkeypatch.setattr(zosmf, "open_url", missing)
    response = api.get("/api/mainframe/datasets/IBMUSER.DEMO.CBL/members/NOPE/content")
    assert (response.status_code, code(response)) == (404, "mainframe_not_found")


def test_stored_artifacts_need_the_token_survive_migration_and_cannot_change(api, data, monkeypatch):
    project = api.post("/api/projects", json={"name": "d"}).json()["id"]
    taken = api.post(f"/api/projects/{project}/import-zosmf", json={"sources": [{"dataset": DATA, "kind": "data"}]})
    url = f"/api/projects/{project}/data-artifacts/{taken.json()['data_artifacts'][0]['id']}"
    db.init_db()  # a restart migrates the same database again
    assert decoded(api.get(url).json()) == b"".join(RECORDS)
    with db.connect() as c:
        stored, kind, digest = c.execute(
            "SELECT content, typeof(content), sha256 FROM data_artifacts").fetchone()
    assert (stored, kind, digest) == (b"".join(RECORDS), "blob", hashlib.sha256(b"".join(RECORDS)).hexdigest())
    for statement in ("UPDATE data_artifacts SET content = x'00'", "DELETE FROM data_artifacts"):
        with pytest.raises(sqlite3.IntegrityError), db.connect() as c:
            c.execute(statement)
    monkeypatch.setattr(settings, "api_token", "t" * 32)
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        assert api.get(url, headers=headers).status_code == 401
    assert api.get(url, headers={"Authorization": f"Bearer {'t' * 32}"}).status_code == 200
