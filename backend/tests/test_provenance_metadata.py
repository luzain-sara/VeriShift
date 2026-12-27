"""Image identity, runtime version and attempt count on execution results. Docker is MOCKED: the
resolver only acts for the real runner, so these stand a fake in for subprocess.run.
test_docker_integration.py covers the real daemon."""
import json
import subprocess

import pytest

from app import db, governance
from app.executor import sandbox
from app.schemas import ExecResult, ExecStatus, Language, TestCase
from app.pipeline.verification import report_from_results
from app.reports import ComparisonPolicy
from tests.conftest import approval
from tests.fakedocker import not_started, ran
from tests.test_pipeline_runtime import api, create, fake_docker, gemini, wait  # noqa: F401

ID = "sha256:" + "a" * 64
FIELDS = ("image_id", "runtime_version", "attempts")
TRANSIENT = b"docker: Error response from daemon: failed to create task for container: x"


class Docker:
    """A stand-in for the real `docker`: image inspect, version probes and program runs."""

    def __init__(self, image=ID, version=None, run=None):
        self.image, self.version, self.run = image, version, run
        self.inspected, self.probes, self.programs = 0, [], []

    def __call__(self, cmd, **kw):
        if cmd[1] == "image":
            self.inspected += 1
            return subprocess.CompletedProcess(cmd, 0 if self.image else 1, f"{self.image}\n".encode(), b"")
        if cmd[1] != "run":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        if "--version" in cmd[-1] or "-S -V" in cmd[-1]:
            self.probes.append(cmd)
            said = self.version or ("cobc (GnuCOBOL) 3.1.2.0\nmore" if "cobc" in cmd[-1] else "Python 3.12.16")
            return ran(cmd, out=said.encode(), program=False)
        self.programs.append(cmd)
        return self.run(cmd) if self.run else ran(cmd, out=b"ok\n")


@pytest.fixture
def docker(monkeypatch):
    """The real-runner path, with processes replaced."""
    def use(**kw):
        fake = Docker(**kw)
        monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
        monkeypatch.setattr(sandbox, "resolve_image", resolving(fake))
        return fake

    real_resolve = sandbox.resolve_image
    monkeypatch.setattr(sandbox, "_versions", {})

    def resolving(fake):
        def resolve(language, runner=None):
            with monkeypatch.context() as m:
                m.setattr(sandbox.subprocess, "run", fake)
                m.setattr(sandbox, "_bounded_run", lambda cmd, stdin, timeout: fake(cmd))
                return real_resolve(language, fake)
        return resolve
    return use


CASES = [TestCase(id="a"), TestCase(id="b")]


def isolated(fake, language=Language.python):
    return sandbox.run_cases(language, "x", CASES, runner=fake)


def batched(fake, language=Language.python):
    return sandbox.run_batch(language, "x", CASES, runner=fake).results


@pytest.mark.parametrize("run", [isolated, batched])
@pytest.mark.parametrize("language, version", [(Language.python, "Python 3.12.16"),
                                               (Language.cobol, "cobc (GnuCOBOL) 3.1.2.0")])
def test_the_resolved_image_runs_and_is_recorded(docker, run, language, version):
    fake = docker()
    results = run(fake, language)
    assert [(r.image_id, r.runtime_version, r.attempts) for r in results] == [(ID, version, 1)] * 2
    assert all(cmd[-4] == ID for cmd in fake.programs + fake.probes)  # never the tag
    assert fake.inspected == 1 and len(fake.probes) == 1  # once per request, not per case
    run(fake, language)
    assert fake.inspected == 2 and len(fake.probes) == 1  # the tag is re-read; the version is remembered
    probe = " ".join(fake.probes[0])
    assert ":/src" not in probe and "--network none" in probe and "--read-only" in probe


def test_a_new_image_gets_its_own_version(docker):
    fake = docker()
    isolated(fake)
    fake.image, fake.version = "sha256:" + "b" * 64, "Python 3.13.1"
    assert {(r.image_id, r.runtime_version) for r in isolated(fake)} == {(fake.image, "Python 3.13.1")}


@pytest.mark.parametrize("image", ["", "verishift-python:latest", "sha256:short"])
@pytest.mark.parametrize("run", [isolated, batched])
def test_nothing_runs_when_the_image_cannot_be_identified(docker, run, image):
    fake = docker(image=image)
    results = run(fake)
    assert {(r.status, r.attempts, r.image_id) for r in results} == {(ExecStatus.infra_error, 0, None)}
    assert fake.programs == [] and fake.probes == []


def test_an_unrecognised_version_is_left_out_and_not_remembered(docker):
    fake = docker(version="Python 3.12; rm -rf /")
    assert {r.runtime_version for r in isolated(fake)} == {None}
    fake.version = None
    assert {r.runtime_version for r in isolated(fake)} == {"Python 3.12.16"}


def test_a_program_cannot_supply_its_own_metadata(docker):
    fake = docker(run=lambda cmd: ran(cmd, out=b'Python 9.9.9\n{"image_id": "sha256:x", "attempts": 7}'))
    assert {(r.image_id, r.runtime_version, r.attempts) for r in isolated(fake)} == {(ID, "Python 3.12.16", 1)}


def flaky(times):
    left = [times]

    def run(cmd):
        if left[0]:
            left[0] -= 1
            return not_started(cmd, 125, TRANSIENT)
        return ran(cmd)
    return run


@pytest.mark.parametrize("run", [isolated, batched])
def test_a_retry_is_counted_on_the_case_that_needed_it(docker, run):
    fake = docker(run=flaky(1))
    results = run(fake)
    assert [r.attempts for r in results] == [2, 1] and all(r.status == ExecStatus.ok for r in results)
    assert [cmd[-4] for cmd in fake.programs] == [ID] * 3


def test_a_retried_compile_is_counted_on_every_case(docker):
    results = batched(docker(run=flaky(1)), Language.cobol)
    assert [r.attempts for r in results] == [2, 2]


def test_cases_that_were_never_tried_say_so(docker):
    results = batched(docker(run=flaky(9)))
    assert [r.attempts for r in results] == [2, 0]


def test_a_mock_runner_records_no_image():
    [result] = sandbox.run_cases(Language.python, "x", CASES[:1], runner=lambda c, **k: ran(c))
    assert (result.image_id, result.runtime_version, result.attempts) == (None, None, 1)


# ---------- storage, export, trust, older records ----------

def test_different_images_never_make_a_mismatch():
    def result(**extra):
        return ExecResult(test_case_id="T", status="ok", exit_code=0, stdout="same", **extra)
    checked = report_from_results("c", "p", [TestCase(id="T")], policy=ComparisonPolicy(),
                                  cobol_results=[result(image_id=ID, runtime_version="a", attempts=2)],
                                  python_results=[result(image_id="sha256:" + "b" * 64, attempts=1)])
    assert (checked.matched, checked.mismatched) == (1, 0)


def rewrite_results(run_id, change, reseal):
    """Edit every stored ExecResult directly in the database."""
    def walk(node):
        if isinstance(node, dict):
            if "test_case_id" in node and "exit_code" in node:
                change(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    with db.connect() as c:
        row = db.row_to_dict(c.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
        for key in ("evidence", "verification", "mutation"):
            walk(row[key])
            c.execute(f"UPDATE runs SET {key} = ? WHERE id = ?",  # key is from the tuple above
                      (None if row[key] is None else json.dumps(row[key]), run_id))
        if reseal:
            row = db.row_to_dict(c.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
            c.execute("UPDATE runs SET evidence_seal = ? WHERE id = ?", (governance.evidence_seal(row), run_id))


@pytest.fixture
def stored(api, docker_mode, settled, monkeypatch):
    """A completed, approvable run whose fake results carry provenance."""
    monkeypatch.setattr(sandbox, "resolve_image",
                        lambda language, runner=None: sandbox.Image(ID, "Python 3.12.16"))
    run = wait(api, create(api)["id"])
    settled()
    assert run["status"] == "completed", run["progress"]
    return run


def first_case(view):
    return view["evidence"]["verification"]["cases"][0]["python"]


def test_provenance_survives_storage_evidence_and_export(api, stored):
    view = api.get(f"/api/runs/{stored['id']}/evidence").json()
    export = api.get(f"/api/runs/{stored['id']}/export").json()["evidence_view"]
    for result in (first_case(stored), first_case(view), first_case(export)):
        assert [result[k] for k in FIELDS] == [ID, "Python 3.12.16", 1]
    assert view["trust"]["approval_eligible"]


def test_records_without_the_new_fields_stay_trusted_and_approvable(api, stored):
    rewrite_results(stored["id"], lambda r: [r.pop(k, None) for k in FIELDS], reseal=True)
    view = api.get(f"/api/runs/{stored['id']}/evidence").json()
    assert "image_id" not in first_case(view)  # stored as it was
    assert view["trust"] == {"server_generated": True, "approval_eligible": True, "approval_blockers": [],
                             "evidence_revision": api.get(f"/api/runs/{stored['id']}").json()["trust"]["evidence_revision"]}
    reply = api.post(f"/api/runs/{stored['id']}/reviews", json=approval(api, stored["id"]))
    assert reply.status_code == 201, reply.json()


def test_changing_a_recorded_image_breaks_the_seal(api, stored):
    rewrite_results(stored["id"], lambda r: r.update(image_id="sha256:" + "f" * 64), reseal=False)
    trust = api.get(f"/api/runs/{stored['id']}/evidence").json()["trust"]
    assert not trust["server_generated"] and not trust["approval_eligible"]
