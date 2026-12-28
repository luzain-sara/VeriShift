"""The banking project (two programs, two copybooks) in the REAL sandbox: an externally supplied candidate with
one defect is caught and cannot be approved; after a repair is applied every case is run again. The repair model
is scripted (never real Gemini output). Skipped unless Docker is reachable."""
import json
from pathlib import Path
import subprocess

import pytest

from app.executor import sandbox
from tests.conftest import approval
from tests.test_pipeline_runtime import api, gemini, wait  # noqa: F401 - fixtures
from tests.test_v2_governance import Repairer, propose
from tests.test_v2_projects import new_project

ok, why = sandbox.docker_available()
pytestmark = pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}")

BANK = Path(__file__).resolve().parents[2] / "samples" / "banking"


def test_defective_external_candidate_is_blocked_then_repaired_and_fully_reverified(api, monkeypatch):
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", subprocess.run)  # the gemini fixture fakes it
    files = [{"path": p.relative_to(BANK).as_posix(), "content": p.read_text(encoding="utf-8")}
             for p in sorted(BANK.rglob("*")) if p.suffix in (".cbl", ".cpy")]
    assert len(files) == 4
    project, snapshot = new_project(api, files)
    good = (BANK / "candidates" / "acctpost.py").read_text(encoding="utf-8")
    bad = good.replace('amount > Decimal("500.00")', 'amount >= Decimal("500.00")')
    assert bad != good
    cases = json.loads((BANK / "suites" / "acctpost.json").read_text(encoding="utf-8"))
    created = api.post("/api/runs", json={"name": "banking defect", "project_id": project, "snapshot_id": snapshot,
                                          "module_path": "ACCTPOST.cbl", "python_source": bad, "test_cases": cases})
    assert created.status_code == 201, created.text
    run = wait(api, created.json()["id"], seconds=600)
    assert run["status"] == "completed" and run["evidence"]["execution_mode"] == "docker", run["progress"]
    found = run["evidence"]["verification"]
    assert found["mismatched"] >= 1 and found["errored"] == 0 and found["total"] == len(cases)
    refused = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert refused.status_code == 409, refused.text

    Repairer(monkeypatch, good)
    proposal = propose(api, run["id"])
    assert proposal.status_code in (200, 201), proposal.text
    applied = api.post(f"/api/runs/{run['id']}/repair-proposals/{proposal.json()['id']}/apply",
                       json={"editor": "r", "expected_candidate_sha256": proposal.json()["base_sha256"]})
    assert applied.status_code in (200, 201, 202), applied.text
    again = wait(api, run["id"], seconds=600)
    assert again["status"] == "completed" and again["evidence"]["execution_mode"] == "docker", again["progress"]
    result = again["evidence"]["verification"]
    assert result["total"] >= len(cases) and result["matched"] == result["total"], again["progress"]
    [done] = api.get(f"/api/runs/{run['id']}/repair-proposals").json()
    after = done["verification_after"]
    assert (after["status"], after["execution_mode"]) == ("executed", "docker") and after["matched"] == after["total"]
    accepted = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert accepted.status_code == 201, accepted.text
