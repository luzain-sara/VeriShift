"""Integration-readiness checks: docs vs code, the pipeline hook + sandbox interface,
candidate-hash invalidation, and the approve guard. SQLite + API; Docker MOCKED or absent."""
import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest

from app import pipeline_hooks
from app.pipeline_runtime.store import SqliteRunStore
from app.schemas import RunResultsUpdate
from app.executor import sandbox
from app.main import app
from app.samples.sample_reports import SAMPLE_COBOL, SAMPLE_PYTHON, sample_evidence
from app.schemas import ExecStatus, Language, TestCase
from tests.fakedocker import FakeBatchDocker

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _hooks():
    pipeline_hooks.clear(); yield; pipeline_hooks.clear()


def mk(client, src=SAMPLE_PYTHON):
    return client.post("/api/runs", json={"name": "t", "cobol_source": SAMPLE_COBOL,
                                          "python_source": src}).json()["id"]


# ---------- 1. documented contracts match the implementation ----------

def test_committed_openapi_matches_live_app():
    committed = json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(app.openapi())), \
        "docs/openapi.json is out of date; regenerate it (see docs/API_INTEGRATION.md)"


def test_api_integration_doc_lists_exactly_the_implemented_endpoints():
    doc = (ROOT / "docs" / "API_INTEGRATION.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"`(GET|POST|PATCH|PUT|DELETE) (/api/[^`\s]+)`", doc))
    documented = {(m, p.replace("{id}", "{run_id}")) for m, p in documented}
    implemented = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}
    assert documented == implemented


# ---------- 2. Luzain's interface: hook + sandbox, no Docker bypass ----------

def test_only_the_sandbox_module_can_start_processes():
    offenders = []
    for f in (ROOT / "backend" / "app").rglob("*.py"):
        if f.name == "sandbox.py":
            continue
        text = f.read_text(encoding="utf-8")
        if re.search(r"\bimport subprocess\b|\bos\.system\(|\bexec\(|\beval\(|os\.popen", text):
            offenders.append(str(f))
    assert offenders == []


@pytest.mark.mock_docker  # real runner, but the docker binary is deliberately missing
def test_no_host_fallback_when_docker_is_missing(tmp_path, monkeypatch):
    """With the REAL runner but no docker binary, code must not run on the host."""
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)
    monkeypatch.setattr(sandbox.settings, "docker_bin", "verishift-no-such-docker-binary")
    marker = tmp_path / "ran_on_host.txt"
    src = f"open({str(marker)!r}, 'w').write('x')"
    r = sandbox.run_case(Language.python, src, TestCase(id="t"))
    b = sandbox.run_batch(Language.python, src, [TestCase(id="t")])
    assert r.status == ExecStatus.infra_error and b.results[0].status == ExecStatus.infra_error
    assert r.execution_mode == "docker"  # the real runner was attempted, nothing executed
    assert not marker.exists()


@pytest.mark.mock_docker
def test_registered_pipeline_is_called_and_can_use_the_sandbox(client, monkeypatch):
    """Simulates Luzain's package: register a callback that executes through run_batch."""
    fake = FakeBatchDocker()
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", fake)
    seen = {}

    def reverify(run_id):
        b = sandbox.run_batch(Language.python, "print(1)", [TestCase(id="a"), TestCase(id="b")])
        seen[run_id] = b

    pipeline_hooks.register_reverify(reverify)
    rid = mk(client)
    j = client.post(f"/api/runs/{rid}/candidate", json={"python_source": "x = 2\n", "editor": "r"}).json()
    assert j["reverification"] == "queued"
    b = seen[rid]
    assert b.execution_mode == "mock" and [r.status for r in b.results] == [ExecStatus.ok] * 2
    assert [c[1] for c in fake.calls] == ["run", "run"]   # went through `docker run`, once per case


# ---------- 3. candidate hashes invalidate every report kind ----------

@pytest.mark.parametrize("kind", ["verification", "mutation", "evidence"])
def test_each_report_kind_goes_stale_on_candidate_change(client, kind):
    rid = mk(client)
    ev = sample_evidence(rid)
    report = ev if kind == "evidence" else ev[kind]
    client.patch(f"/api/runs/{rid}", json={"status": "running", kind: report})
    assert client.get(f"/api/runs/{rid}/evidence").json()["stale"] is False
    SqliteRunStore().update(rid, RunResultsUpdate(python_source=SAMPLE_PYTHON + "# changed\n"))  # pipeline write
    v = client.get(f"/api/runs/{rid}/evidence").json()
    assert v["stale"] is True and v["stale_reasons"] == [f"{kind} was produced for a different candidate"]


def test_candidate_hash_is_sha256_of_utf8_source_and_line_endings_matter(client):
    src = "print('Zinsberechnung – €')\n"
    rid = mk(client, src)
    assert client.get(f"/api/runs/{rid}/evidence").json()["candidate_sha256"] == \
        hashlib.sha256(src.encode("utf-8")).hexdigest()
    rid2 = mk(client, src.replace("\n", "\r\n"))
    assert client.get(f"/api/runs/{rid2}/evidence").json()["candidate_sha256"] != \
        hashlib.sha256(src.encode("utf-8")).hexdigest()


def test_legacy_reports_without_hash_are_never_flagged(client):
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "running", "verification": {"passed": 3}})
    client.patch(f"/api/runs/{rid}", json={"python_source": "changed\n"})
    assert client.get(f"/api/runs/{rid}/evidence").json()["stale"] is False  # documented limitation


# ---------- 4. approve guard ----------

def test_approve_refused_for_stale_evidence_but_reject_allowed(client):
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "running", "evidence": sample_evidence(rid)})
    SqliteRunStore().update(rid, RunResultsUpdate(python_source="changed\n"))  # pipeline write
    client.patch(f"/api/runs/{rid}", json={"status": "completed"})
    r = client.post(f"/api/runs/{rid}/reviews", json={"reviewer": "r", "decision": "approve"})
    assert r.status_code == 409 and "different run or candidate" in r.json()["detail"]
    for d in ("reject", "needs_changes"):
        assert client.post(f"/api/runs/{rid}/reviews", json={"reviewer": "r", "decision": d,
                                                             "comment": "c"}).status_code == 201


def test_approve_refused_while_running(client):
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "running"})
    assert client.post(f"/api/runs/{rid}/reviews",
                       json={"reviewer": "r", "decision": "approve"}).status_code == 409


def test_approve_refused_for_unbound_sample_evidence_and_legacy_runs(client):
    # Ready evidence is accepted: see test_api_rules.py. Sample evidence lacks the suite binding.
    rid = mk(client)
    client.patch(f"/api/runs/{rid}", json={"status": "completed", "evidence": sample_evidence(rid)})
    r = client.post(f"/api/runs/{rid}/reviews", json={"reviewer": "r", "decision": "approve"})
    assert r.status_code == 409 and "fingerprint" in r.json()["detail"]
    legacy = client.post("/api/runs", json={"name": "l", "cobol_source": "X"}).json()["id"]
    client.patch(f"/api/runs/{legacy}", json={"status": "completed"})
    assert client.post(f"/api/runs/{legacy}/reviews", json={"reviewer": "r", "decision": "approve"}).status_code == 409
