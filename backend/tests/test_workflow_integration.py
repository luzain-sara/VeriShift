"""The routes, the runner and the intelligence code together, really executed. The Python is genuine
Gemini output RECORDED by Member 1 (docs/v2/evidence) and replayed here: no model is called."""
import json
import re
from types import SimpleNamespace

import pytest

from app.executor import sandbox
from app.pipeline.contracts import Budget
from app.pipeline.intelligence import GoogleGeminiGateway
from app.pipeline.workflow_assurance import assure
from app.pipeline.workflow_contracts import Scenario, WorkflowCandidate, WorkflowExecution
from app.pipeline.workflow_parity import compare_executions
from app.pipeline.workflow_repair import judge, repair
from app.pipeline_runtime.executor import SandboxExecutor
from app.workflows import execution, modernize
from tests import workflow_fixture as fx
from tests.test_workflows import finished

ok, why = sandbox.docker_available()
pytestmark = [pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}"),
              pytest.mark.skipif(fx.BANK is None, reason="Connect's bank-batch sample is not in this checkout")]
EVIDENCE = fx.ROOT / "docs" / "v2" / "evidence"


def recorded(name: str):
    return json.loads((EVIDENCE / name).read_text(encoding="utf-8"))


def replay(answer) -> GoogleGeminiGateway:
    client = SimpleNamespace(models=SimpleNamespace(
        generate_content=lambda **kw: SimpleNamespace(usage_metadata=None, text=json.dumps(answer(kw)))))
    return GoogleGeminiGateway(model="recorded-replay", client=client, attempts=1, cache_size=0)


def test_recorded_gemini_candidate_parity_repair_and_assurance(client, monkeypatch):
    live = recorded("workflow-bank-batch-live.json")
    modules = {m["program"]: m["python"] for m in live["modules"]}

    def translation(kw):
        program = re.search(r"PROGRAM-ID\. (\w+)\.", kw["contents"]).group(1)
        return {"explanation": "recorded Gemini translation", "candidate": modules[program], "rules": [],
                "uncertainties": [], "unsupported_constructs": []}

    modernize._cache.clear()
    monkeypatch.setattr(modernize, "gateway_factory", lambda: replay(translation))
    project = client.post("/api/projects", json={"name": "integration"}).json()["id"]
    files = [{"path": p, "content": c} for p, c in fx.bank_files().items()]
    assert client.post(f"/api/projects/{project}/import", json={"files": files}).status_code == 201
    generated = finished(client, client.post(f"/api/projects/{project}/workflow-modernizations", json={}))
    assert generated["status"] == "completed", generated["problems"] or generated["steps"]
    assert generated["steps"][-1]["stdout"].splitlines()[-1] == "TOTAL 40787.50"
    assert generated["execution"]["order"] == ["DLYEXTR.EXTRACT", "DLYINT.INTEREST", "DLYRPT.REPORT"]

    scenarios = {s["parity"]["scenario_id"]:
                 {"DEMO.BANK.CUSTOMER": s["cobol"]["final_datasets"]["DEMO.BANK.CUSTOMER"]}
                 for s in live["scenarios"]}
    originals = {}

    def both_sides(run):
        """Parity of this run's candidate on every retained scenario, from the public routes."""
        candidate, found = WorkflowCandidate.model_validate_json(json.dumps(run["candidate"])), []
        for name, datasets in scenarios.items():
            sides = []
            for side in ("cobol", "python"):
                done = finished(client, client.post("/api/workflow-runs", json={
                    "project_id": project, "side": side, "candidate_run_id": run["id"],
                    "datasets": datasets, "scenario_id": name}))
                assert {s["execution_mode"] for s in done["steps"]} == {"docker"}, done["steps"]
                assert done["candidate_sha256"] == run["candidate_sha256"]
                sides.append(WorkflowExecution.model_validate_json(json.dumps(done["execution"])))
            originals[name] = sides[0]
            found.append((compare_executions(candidate, *sides), *sides))
        return candidate, found

    _, matched = both_sides(generated)
    assert [p.verdict for p, _, _ in matched] == ["match"] * 4, [p for p, _, _ in matched]

    # the recorded defect (seeded by the script, not by Gemini) and the recorded Gemini repair of it
    record = recorded("workflow-bank-batch-repair-replay.json")["repair"]
    seeded = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "parent_run_id": generated["id"],
        "modules": modules | {"ACCTINT": record["python_before"]}}))
    broken, before = both_sides(seeded)
    first = next(row for row in before if row[0].verdict == "mismatch")
    assert first[0].first_divergence == "DLYINT.INTEREST"
    name = first[0].scenario_id
    made = repair(broken, *first, scenarios[name], budget=Budget(), gemini=replay(lambda kw: {
        "candidate": record["python_after"], "reason": record["reason"], "uncertainties": []}))
    fixed = finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": "python", "parent_run_id": seeded["id"],
        "candidate": made.candidate.model_dump(mode="json")}))
    assert (fixed["status"], fixed["parent_run_id"], fixed["origin"]) == ("completed", seeded["id"], "submitted")
    assert fixed["candidate_sha256"] == made.candidate.candidate_sha256 != seeded["candidate_sha256"]
    repaired, after = both_sides(fixed)
    verdict = judge(made.step_id, [p for p, _, _ in before], [p for p, _, _ in after])
    assert verdict["decision"] == "awaiting_review" and verdict["all_scenarios_match"], verdict
    # the public routes reach the same verdicts from the stored runs of this real execution
    runs = client.get(f"/api/projects/{project}/workflow-runs").json()
    references = [r["id"] for r in runs if r["side"] == "cobol" and r["candidate_sha256"] == generated["candidate_sha256"]]
    divergent = [r["id"] for r in runs if r["side"] == "python" and r["candidate_sha256"] == seeded["candidate_sha256"]]
    compared = [client.get(f"/api/workflow-runs/{p}/parity", params={"reference_run_id": c}) for p in divergent
                for c in references]
    compared = [x.json() for x in compared if x.status_code == 200]
    assert "DLYINT.INTEREST" in {x["first_divergence"] for x in compared}, compared
    assert {x["execution_mode"] for x in compared} == {"docker"}

    start = next(x for x in compared if x["first_divergence"] == "DLYINT.INTEREST")
    monkeypatch.setattr(modernize, "gateway_factory", lambda: replay(lambda kw: {
        "candidate": record["python_after"], "reason": record["reason"], "uncertainties": []}))
    queued = client.post(f"/api/workflow-runs/{start['run_id']}/repair", json={
        "reference_run_id": start["reference_run_id"], "expected_candidate_sha256": start["candidate_sha256"]})
    assert queued.status_code == 201, queued.text
    assert queued.json()["candidate_sha256"] == fixed["candidate_sha256"]
    finished(client, SimpleNamespace(status_code=202, json=queued.json, text=queued.text))  # 201, then poll
    # the modernization's own "preview" run is a retained scenario too, so it needs its original behaviour
    finished(client, client.post("/api/workflow-runs", json={"project_id": project, "side": "cobol"}))
    judged = client.get(f"/api/workflow-runs/{queued.json()['id']}/judgement").json()
    assert judged["changed_programs"] == ["ACCTINT"] and judged["target_steps"] == ["DLYINT.INTEREST"], judged
    assert (judged["decision"], judged["all_scenarios_match"], judged["review_eligible"]) == (
        "awaiting_review", True, True), judged
    assert len(judged["scenarios"]) == 5 and not judged["missing"] and judged["approval_supported"]

    # a person's acceptance, on evidence from this real execution; the seeded defect can only be rejected
    finished(client, client.post("/api/workflow-runs", json={"project_id": project, "side": "cobol"}))
    url = f"/api/workflow-runs/{queued.json()['id']}"
    found = client.get(f"{url}/review").json()
    assert found["eligible"] and len(found["required_scenarios"]) == 4, found["blockers"]
    decision = {"reviewer": "integration test", "decision": "approve",
                "expected_candidate_sha256": found["candidate_sha256"],
                "expected_evidence_revision": found["evidence_revision"]}
    assert client.post(f"{url}/reviews", json=decision).status_code == 201
    assert client.get(f"{url}/judgement").json()["human_decision"] == "approve"
    refused = client.get(f"/api/workflow-runs/{start['run_id']}/review").json()
    assert not refused["eligible"] and "mismatch" in {b["code"] for b in refused["blockers"]}, refused

    for run in (generated, seeded):   # earlier candidates and their records are untouched
        assert client.get(f"/api/workflow-runs/{run['id']}").json() == run

    report = assure(repaired, [(Scenario(id=n, datasets=d, origin="manual"), originals[n])
                               for n, d in scenarios.items()],
                    execute=SandboxExecutor(),
                    run_original=lambda s: execution.run_workflow(repaired, s, "cobol", budget=Budget()))
    assert report["candidate_sha256"] == fixed["candidate_sha256"] and not report["behavioural_defects"], report
    assert report["score_after"]["killed"] > 0, report["programs"]
