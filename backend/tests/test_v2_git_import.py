"""GitHub archive import. The network call is replaced with archives built here; the live service is
not contacted by these tests."""
import io
import stat
import urllib.error
import zipfile

import pytest

from app.projects import git_source
from tests.test_pipeline_runtime import api, gemini  # noqa: F401  (fixtures)

SHA = "0123456789abcdef0123456789abcdef01234567"
URL = "https://github.com/example-org/cobol-demo"
PROGRAM = "IDENTIFICATION DIVISION.\nPROGRAM-ID. DEMO.\nPROCEDURE DIVISION.\n    STOP RUN.\n"


def archive(files: dict, comment: str = SHA, links: tuple = ()) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("cobol-demo-main/", b"")
        for name, content in files.items():
            z.writestr(f"cobol-demo-main/{name}", content)
        for name in links:
            info = zipfile.ZipInfo(f"cobol-demo-main/{name}")
            info.create_system, info.external_attr = 3, (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, "../../etc/passwd")
        z.comment = comment.encode()
    return buffer.getvalue()


@pytest.fixture
def github(monkeypatch):
    """Serve `github.data` (or raise `github.error`) and record the requested URLs."""
    class Fake:
        data, error, urls = archive({"src/DEMO.cbl": PROGRAM}), None, []

        def open(self, url):
            self.urls.append(url)
            if self.error:
                raise self.error
            return io.BytesIO(self.data)
    fake = Fake()
    fake.urls = []
    monkeypatch.setattr(git_source, "open_url", fake.open)
    return fake


def new_project(api) -> int:
    return api.post("/api/projects", json={"name": "git"}).json()["id"]


def post(api, project, **body):
    return api.post(f"/api/projects/{project}/import-git", json={"repository_url": URL} | body)


def test_import_records_the_commit_and_what_was_left_out(api, github):
    github.data = archive({"src/DEMO.cbl": PROGRAM, "README.md": "hello", "build.sh": "rm -rf /",
                           ".gitmodules": "[submodule]", "src/OLD.cpy": b"\xc1\xc2\x40\xff",
                           "src/BIG.cbl": "X" * (git_source.MAX_FILE_BYTES + 1),
                           "src/LFS.cbl": "version https://git-lfs.github.com/spec/v1\n"}, links=("src/LINK.cbl",))
    project = new_project(api)
    r = post(api, project, ref="main")
    assert r.status_code == 201
    body = r.json()
    assert github.urls == ["https://codeload.github.com/example-org/cobol-demo/zip/main"]
    assert body["source"] == {"repository": URL, "ref": "main", "commit_sha": SHA, "subdirectory": ""}
    assert [f["path"] for f in body["files"]] == ["src/DEMO.cbl"]
    reasons = {s["path"]: s["reason"] for s in body["skipped"]}
    assert reasons["src/LINK.cbl"] == "symbolic link" and "UTF-8" in reasons["src/OLD.cpy"]
    assert "exceeds" in reasons["src/BIG.cbl"] and "LFS" in reasons["src/LFS.cbl"]
    assert "build.sh" in reasons and body["skipped_count"] == len(body["skipped"]) == 7
    assert "submodules" in body["notes"][0]

    again = post(api, project, ref=SHA)
    assert again.status_code == 200 and again.json()["created"] is False
    listing = api.get(f"/api/projects/{project}/files").json()
    assert [o["ref"] for o in listing["origins"]] == ["main", SHA]


def test_subdirectory_limits_the_import(api, github):
    github.data = archive({"a/ONE.cbl": PROGRAM, "b/TWO.cbl": PROGRAM})
    body = post(api, new_project(api), subdirectory="b/").json()
    assert [f["path"] for f in body["files"]] == ["b/TWO.cbl"] and body["skipped_count"] == 0
    assert post(api, new_project(api), subdirectory="../x").status_code == 422


@pytest.mark.parametrize("url", [
    "http://github.com/a/b", "https://user:token@github.com/a/b", "https://github.com:8443/a/b",
    "https://gitlab.com/a/b", "https://github.com.evil.test/a/b", "https://127.0.0.1/a/b",
    "ssh://git@github.com/a/b", "file:///etc/passwd", "git://github.com/a/b", "ext::sh -c id",
    "https://github.com/a/b?x=1", "https://github.com/a/b/tree/main", "https://github.com/a/..",
    "https://github.com/a/b\n",
])
def test_other_addresses_are_refused_without_any_request(api, github, url):
    r = post(api, new_project(api), repository_url=url)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_repository" and github.urls == []
    assert "token" not in r.text


@pytest.mark.parametrize("ref", ["-upload-pack=x", "../main", "a..b", "a b", "a?b", "a#b", "main/", "x.lock"])
def test_unsafe_refs_are_refused(api, github, ref):
    r = post(api, new_project(api), ref=ref)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_ref" and github.urls == []


def _http(code):
    return urllib.error.HTTPError("u", code, "m", {}, None)


@pytest.mark.parametrize("error,status,code", [
    (_http(404), 404, "repository_not_found"), (_http(302), 502, "fetch_failed"),
    (_http(500), 502, "fetch_failed"), (TimeoutError(), 504, "fetch_timeout"),
    (urllib.error.URLError(TimeoutError()), 504, "fetch_timeout"),
    (urllib.error.URLError("secret-proxy:pw@host"), 502, "fetch_failed"),
])
def test_network_failures_are_reported_without_details(api, github, error, status, code):
    github.error = error
    project = new_project(api)
    r = post(api, project)
    assert (r.status_code, r.json()["detail"]["code"]) == (status, code) and "secret" not in r.text
    assert api.get(f"/api/projects/{project}").json()["snapshots"] == []


@pytest.mark.parametrize("data,ref,code", [
    (b"not a zip", "main", "invalid_archive"),
    (archive({"A.cbl": PROGRAM}, comment=""), "main", "invalid_archive"),
    (archive({"A.cbl": PROGRAM}), "f" * 40, "commit_mismatch"),
    (archive({"README.md": "x"}), "main", "invalid_import"),
    (archive({f"P{i}.cbl": PROGRAM for i in range(201)}), "main", "invalid_import"),
    (archive({"a.cbl": PROGRAM, "A.cbl": PROGRAM}), "main", "invalid_import"),
])
def test_unusable_archives_store_nothing(api, github, data, ref, code):
    github.data = data
    project = new_project(api)
    r = post(api, project, ref=ref)
    assert r.json()["detail"]["code"] == code
    assert api.get(f"/api/projects/{project}").json()["snapshots"] == []


def test_archive_and_entry_limits(api, github, monkeypatch):
    monkeypatch.setattr(git_source, "MAX_ARCHIVE_BYTES", 10)
    assert post(api, new_project(api)).status_code == 413
    monkeypatch.setattr(git_source, "MAX_ARCHIVE_BYTES", 10_000_000)
    monkeypatch.setattr(git_source, "MAX_ENTRIES", 1)
    assert post(api, new_project(api)).json()["detail"]["code"] == "repository_too_large"


def test_an_unknown_project_makes_no_request(api, github):
    assert post(api, 999).status_code == 404 and github.urls == []


def test_redirects_are_not_followed():
    assert git_source._NoRedirect().redirect_request(None, None, 302, "", {}, "http://127.0.0.1/") is None
