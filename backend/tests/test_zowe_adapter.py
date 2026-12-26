"""The Zowe provider. Needs Node and `npm ci` in zowe-adapter/ for the end-to-end test; the mainframe is
always a stand-in, so nothing here shows real Zowe or z/OSMF connectivity."""
import os
from pathlib import Path
import shutil
import socket
import subprocess

from pydantic import SecretStr
import pytest

from app.config import settings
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
