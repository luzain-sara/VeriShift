"""The Zowe provider. Needs Node and `npm ci` in zowe-adapter/ for the end-to-end test; the mainframe is
always a stand-in, so nothing here shows real Zowe or z/OSMF connectivity."""
import base64
import os
from pathlib import Path
import shutil
import socket
import subprocess

from pydantic import SecretStr
import pytest

from app.config import settings
from app.projects import zosmf
from tests.test_pipeline_runtime import api, gemini  # noqa: F401  (fixtures)

ADAPTER = Path(__file__).resolve().parents[2] / "zowe-adapter"
TOKEN = "service-token-for-tests"
NODE = shutil.which("node")


def configure(monkeypatch, port, **changes):
    values = {"mainframe_provider": "zowe", "zowe_adapter_url": f"http://127.0.0.1:{port}",
              "zowe_adapter_token": SecretStr(TOKEN), "zosmf_allowed_datasets": ["IBMUSER.DEMO.**"],
              "zosmf_url": "", "zosmf_user": "", "zosmf_password": SecretStr("")} | changes
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value)


def code(response) -> str:
    return response.json()["detail"]["code"]


@pytest.fixture
def stack():
    if not NODE or not (ADAPTER / "node_modules" / "@zowe").is_dir():
        pytest.skip("Node or zowe-adapter/node_modules is missing")
    process = subprocess.Popen([NODE, "test/stack.js"], cwd=ADAPTER, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               text=True, env=os.environ | {"ZOWE_ADAPTER_TOKEN": TOKEN})
    try:
        yield int(process.stdout.readline())
    finally:
        process.kill()
        process.wait(10)


def test_browse_and_import_through_the_sdk(api, monkeypatch, stack):
    configure(monkeypatch, stack)
    assert api.get("/api/mainframe/status").json()["configured"] is True
    assert api.post("/api/mainframe/test").json()["datasets_visible"] == 2
    assert api.get("/api/mainframe/datasets").json()["datasets"] == ["IBMUSER.DEMO.CBL", "IBMUSER.DEMO.CPY"]
    assert api.get("/api/mainframe/datasets/ibmuser.demo.cbl/members").json()["members"] == ["MAIN"]
    project = api.post("/api/projects", json={"name": "z"}).json()["id"]
    body = {"sources": [{"dataset": "IBMUSER.DEMO.CBL"},
                        {"dataset": "IBMUSER.DEMO.CPY", "members": ["calc"], "kind": "copybook"}]}
    imported = api.post(f"/api/projects/{project}/import-zosmf", json=body)
    assert imported.status_code == 201 and TOKEN not in imported.text
    assert [f["path"] for f in imported.json()["files"]] == ["IBMUSER.DEMO.CBL/MAIN.cbl", "IBMUSER.DEMO.CPY/CALC.cpy"]
    assert api.post(f"/api/projects/{project}/import-zosmf", json=body).status_code == 200  # same snapshot
    deps = api.get(f"/api/projects/{project}/dependencies", params={"module_path": "IBMUSER.DEMO.CBL/MAIN.cbl"})
    assert deps.json()["module"]["supported"] is True
    origin = api.get(f"/api/projects/{project}/files").json()["origins"][0]
    assert origin["repository"].startswith("zowe://127.0.0.1:") and str(stack) not in origin["repository"]
    before = api.get(f"/api/projects/{project}/files").json()
    missing = api.post(f"/api/projects/{project}/import-zosmf",
                       json={"sources": [{"dataset": "IBMUSER.DEMO.CBL", "members": ["MAIN", "NOPE"]}]})
    assert code(missing) == "mainframe_not_found"
    assert api.get(f"/api/projects/{project}/files").json() == before  # a partial import stores nothing


def test_a_wrong_service_token_is_a_configuration_error(api, monkeypatch, stack):
    configure(monkeypatch, stack, zowe_adapter_token=SecretStr("another-token-entirely"))
    response = api.post("/api/mainframe/test")
    assert code(response) == "mainframe_not_configured" and "another-token" not in response.text


def test_without_a_running_adapter_only_mainframe_routes_fail(api, monkeypatch):
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        port = spare.getsockname()[1]
    configure(monkeypatch, port)
    response = api.post("/api/mainframe/test")
    assert (response.status_code, code(response)) == (502, "mainframe_unreachable") and TOKEN not in response.text
    assert api.get("/api/projects").status_code == 200


@pytest.mark.parametrize("changes", [
    {"zowe_adapter_url": "http://mainframe.example:8765"}, {"zowe_adapter_url": "https://127.0.0.1:8765"},
    {"zowe_adapter_url": "http://u:p@127.0.0.1:8765"}, {"zowe_adapter_token": SecretStr("")},
    {"zosmf_allowed_datasets": ["*"]}])
def test_the_token_is_only_sent_to_a_complete_local_configuration(api, monkeypatch, changes):
    configure(monkeypatch, 8765, **changes)
    assert api.get("/api/mainframe/status").json()["configured"] is False
    assert code(api.post("/api/mainframe/test")) == "mainframe_not_configured"



# ---------- read-only member and USS file routes ----------

MEMBERS = "/api/mainframe/datasets/{}/members/{}"


def test_one_member_is_read_without_storing_anything(api, monkeypatch, stack):
    configure(monkeypatch, stack)
    listing = api.get("/api/mainframe/datasets").json()["datasets"]
    dataset, member = next((d, m) for d in listing
                           for m in api.get(f"/api/mainframe/datasets/{d}/members").json()["members"][:1])
    before = api.get("/api/projects").json()
    body = api.get(MEMBERS.format(dataset.lower(), member.lower()))
    assert body.status_code == 200, body.text
    assert body.json()["dataset"] == dataset and body.json()["member"] == member and body.json()["content"]
    assert api.get("/api/projects").json() == before
    missing = api.get(MEMBERS.format(dataset, "NOSUCH"))
    assert missing.status_code == 404 and code(missing) == "mainframe_not_found"
    gone = api.get(MEMBERS.format("IBMUSER.DEMO.NOSUCH", member))
    assert gone.status_code == 404 and code(gone) == "mainframe_not_found"
    assert code(api.get(MEMBERS.format("OTHER.DATA", member))) == "dataset_not_allowed"
    assert code(api.get(MEMBERS.format(dataset, "bad.name"))) == "invalid_member"
    assert code(api.get(MEMBERS.format("1BAD..NAME", member))) == "invalid_dataset"


def test_member_and_uss_reads_report_connection_failures(api, monkeypatch):
    configure(monkeypatch, 9)  # nothing listens there
    for url in (MEMBERS.format("IBMUSER.DEMO.CBL", "MAIN"), "/api/mainframe/uss/file?path=/u/veri/a"):
        refused = api.get(url)
        assert refused.status_code == 502 and code(refused) == "mainframe_unreachable", refused.text


def test_reads_need_the_service_token(api, monkeypatch):
    monkeypatch.setattr(settings, "api_token", "service-token-for-this-test")
    for url in (MEMBERS.format("IBMUSER.DEMO.CBL", "MAIN"), "/api/mainframe/uss/file?path=/u/veri/a"):
        assert api.get(url).status_code == 401


def test_uss_file_read(api, monkeypatch, stack):
    configure(monkeypatch, stack)
    from app.projects import zowe
    connection = zosmf.profile()
    zowe.uss_create(connection, "readtest", {"a.py": "print('é')\n".encode("utf-8"), "bin": b"\x00\x01",
                                             "latin": b"\xff\xfe"}, 60)
    root = api.get("/api/mainframe/uss").json()["path"]
    ok = api.get("/api/mainframe/uss/file", params={"path": f"{root}/readtest/a.py"})
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"path": f"{root}/readtest/a.py", "content": "print('é')\n"}
    for name in ("bin", "latin"):
        assert code(api.get("/api/mainframe/uss/file", params={"path": f"{root}/readtest/{name}"})) == "not_text"
    missing = api.get("/api/mainframe/uss/file", params={"path": f"{root}/readtest/none"})
    assert missing.status_code == 404 and code(missing) == "mainframe_not_found"
    for bad in ("/etc/passwd", f"{root}/../etc/passwd", f"{root}/readtest/.."):
        refused = api.get("/api/mainframe/uss/file", params={"path": bad})
        assert refused.status_code == 403 and code(refused) == "path_not_allowed", bad
    assert api.get("/api/mainframe/uss/file").status_code == 422


@pytest.fixture
def sequential(monkeypatch):
    monkeypatch.setenv("FAKE_SEQUENTIAL", "1")


def test_sequential_records_through_the_sdk(api, monkeypatch, sequential, stack):
    configure(monkeypatch, stack)
    details = {d["name"]: d for d in api.get("/api/mainframe/datasets").json()["details"]}
    assert details["IBMUSER.DEMO.DATA"]["organization"] == "sequential"
    body = api.get("/api/mainframe/datasets/IBMUSER.DEMO.DATA/content").json()
    assert base64.b64decode(body["content"]) == bytes.fromhex("c1400d0a00ff4040") + b"\x40" * 8
    assert body["record_lengths"] == [8, 8] and body["source"].startswith("zowe://")
