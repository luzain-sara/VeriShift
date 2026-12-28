"""The z/OSMF connector against a fake server. No mainframe is contacted; live behaviour is untested."""
import io
import json
import ssl
import urllib.error
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import SecretStr
import pytest

from app.config import settings
from app.projects import zosmf
from tests.test_pipeline_runtime import api, gemini  # noqa: F401  (fixtures)

SECRET = "pw-must-not-leak"
MEMBERS = {
    ("IBMUSER.DEMO.CBL", "MAIN"): "IDENTIFICATION DIVISION.\nPROGRAM-ID. MAIN.\nPROCEDURE DIVISION.\n"
                                  "    COPY CALC.\n    STOP RUN.\n",
    ("IBMUSER.DEMO.CPY", "CALC"): "    DISPLAY 1.\n",
}


@pytest.fixture
def server(monkeypatch):
    class Fake:
        requests, error = [], None
        sequential: dict = {}   # name -> (recfm, lrecl, records)
        organizations: dict = {}  # name -> listed attributes, overriding the defaults
        records: dict = {}      # (dataset, member) -> records

        def open(self, request, ca_file):
            self.requests.append(request)
            if self.error:
                raise self.error
            parts = urlsplit(request.full_url)
            path = unquote(parts.path)
            if path == "/zosmf/restfiles/ds":
                level = parse_qs(parts.query)["dslevel"][0]
                rows = {d: {"dsorg": "PO", "recfm": "FB", "lrecl": "80"} for d, _ in MEMBERS}
                rows |= {d: {"dsorg": "PS", "recfm": r, "lrecl": str(n)} for d, (r, n, _) in self.sequential.items()}
                rows |= self.organizations | {"SYS1.SECRET": {"dsorg": "PS"}}
                body = {"items": [{"dsname": d, **row} for d, row in rows.items()
                                  if level.endswith(".**") or d in (level, "SYS1.SECRET")]}
            elif path.endswith("/member"):
                wanted = path.split("/")[-2]
                body = {"items": [{"member": m} for d, m in MEMBERS if d == wanted]}
            else:
                dataset, _, member = path.rsplit("/", 1)[1].partition("(")
                kind = request.get_header("X-ibm-data-type")
                if kind in ("record", "binary"):
                    if member:
                        records = self.records.get((dataset, member[:-1]))
                        records = records or [line.encode() for line in MEMBERS[(dataset, member[:-1])].splitlines()]
                    else:
                        records = self.sequential[dataset][2]
                    prefix = (lambda r: len(r).to_bytes(4, "big")) if kind == "record" else (lambda r: b"")
                    return io.BytesIO(b"".join(prefix(r) + r for r in records))
                return io.BytesIO(MEMBERS[(dataset, member[:-1])].encode())
            return io.BytesIO(json.dumps(body).encode())

    fake = Fake()
    fake.requests = []
    monkeypatch.setattr(zosmf, "open_url", fake.open)
    for key, value in (("zosmf_url", "https://mainframe.example:443"), ("zosmf_user", "IBMUSER"),
                       ("zosmf_password", SecretStr(SECRET)), ("zosmf_allowed_datasets", ["IBMUSER.DEMO.**"])):
        monkeypatch.setattr(settings, key, value)
    return fake


def code(response) -> str:
    return response.json()["detail"]["code"]


def test_unconfigured_connector_does_not_affect_the_rest(api):
    status = api.get("/api/mainframe/status").json()
    assert status["configured"] is False and "VERISHIFT_ZOSMF_URL" in status["problem"]
    assert code(api.get("/api/mainframe/datasets")) == "mainframe_not_configured"
    assert api.get("/api/projects").status_code == 200


def test_discovery_and_import(api, server):
    status = api.get("/api/mainframe/status")
    assert status.json()["host"] == "mainframe.example:443" and SECRET not in status.text and not server.requests
    assert api.post("/api/mainframe/test").json() == {"ok": True, "host": "mainframe.example:443",
                                                      "datasets_visible": 2, "truncated": False}
    assert api.get("/api/mainframe/datasets").json()["datasets"] == ["IBMUSER.DEMO.CBL", "IBMUSER.DEMO.CPY"]
    assert api.get("/api/mainframe/datasets/ibmuser.demo.cbl/members").json()["members"] == ["MAIN"]

    project = api.post("/api/projects", json={"name": "z"}).json()["id"]
    r = api.post(f"/api/projects/{project}/import-zosmf", json={"sources": [
        {"dataset": "IBMUSER.DEMO.CBL"}, {"dataset": "IBMUSER.DEMO.CPY", "members": ["calc"], "kind": "copybook"}]})
    assert r.status_code == 201
    assert [f["path"] for f in r.json()["files"]] == ["IBMUSER.DEMO.CBL/MAIN.cbl", "IBMUSER.DEMO.CPY/CALC.cpy"]
    deps = api.get(f"/api/projects/{project}/dependencies",
                   params={"module_path": "IBMUSER.DEMO.CBL/MAIN.cbl"}).json()
    assert deps["module"]["supported"] is True
    origin = api.get(f"/api/projects/{project}/files").json()["origins"][0]
    assert origin["repository"] == "zosmf://mainframe.example:443" and origin["commit_sha"] == ""
    assert all(request.get_method() == "GET" for request in server.requests)
    assert SECRET not in r.text


@pytest.mark.parametrize("dataset,expected", [
    ("SYS1.SECRET", "dataset_not_allowed"), ("IBMUSER.DEMOX.CBL", "dataset_not_allowed"),
    ("IBMUSER.DEMO.CBL?x=1", "invalid_dataset"), ("IBMUSER.DEMO.CBL(MAIN)", "invalid_dataset"),
])
def test_only_allowlisted_datasets_are_read(api, server, dataset, expected):
    project = api.post("/api/projects", json={"name": "z"}).json()["id"]
    r = api.post(f"/api/projects/{project}/import-zosmf", json={"sources": [{"dataset": dataset}]})
    assert code(r) == expected and not server.requests


def test_a_member_name_cannot_change_the_request(api, server):
    project = api.post("/api/projects", json={"name": "z"}).json()["id"]
    r = api.post(f"/api/projects/{project}/import-zosmf",
                 json={"sources": [{"dataset": "IBMUSER.DEMO.CBL", "members": ["../X"]}]})
    assert code(r) == "invalid_member" and not server.requests


def _http(status):
    return urllib.error.HTTPError("u", status, "m", {}, None)


@pytest.mark.parametrize("error,status,expected", [
    (_http(401), 502, "mainframe_auth_failed"), (_http(404), 404, "mainframe_not_found"),
    (_http(302), 502, "mainframe_error"), (TimeoutError(), 504, "mainframe_timeout"),
    (urllib.error.URLError(ssl.SSLError("bad")), 502, "mainframe_tls_failed"),
    (urllib.error.URLError(f"refused {SECRET}"), 502, "mainframe_unreachable"),
])
def test_connection_errors_are_clear_and_carry_no_secrets(api, server, error, status, expected):
    server.error = error
    r = api.post("/api/mainframe/test")
    assert (r.status_code, code(r)) == (status, expected) and SECRET not in r.text


@pytest.mark.parametrize("url", ["http://mainframe.example", "https://user:pw@mainframe.example", "file:///etc"])
def test_an_unsafe_profile_is_refused(api, server, monkeypatch, url):
    monkeypatch.setattr(settings, "zosmf_url", url)
    assert code(api.post("/api/mainframe/test")) == "mainframe_not_configured" and not server.requests
    assert zosmf._NoRedirect().redirect_request(None, None, 302, "", {}, "https://other/") is None
