"""The comparison, repair and judgement routes. Controlled: the programs run outside Docker (mock), the
"COBOL" side is a correct hand-written Python stand-in and the model answer is scripted."""
import json
import re
from types import SimpleNamespace

import pytest

from app.executor import sandbox
from app.pipeline.intelligence import GoogleGeminiGateway
from app.schemas import Language
from app.workflows import modernize
from tests import workflow_fixture as fx
from tests.test_workflows import finished, import_project

# wrong only when the total is above 50, so one scenario shows it and one does not
DEFECT = fx.python_modules()["TOTAL"].replace("total = sum(", "total = min(50, sum(").replace(
    "splitlines())", "splitlines()))")
INPUTS = {"small": "010\n020\n", "large": "040\n050\n"}


@pytest.fixture
def stand_in(monkeypatch):
    def run_case(language, source, case, **kwargs):
        if language == Language.cobol:
            source = fx.python_modules()[re.search(r"PROGRAM-ID\. (\w+)\.", source).group(1)]
        return fx.local_python(Language.python, source, case)

    monkeypatch.setattr(sandbox, "run_case", run_case)


def model(monkeypatch, source):
    answer = {"candidate": source, "reason": "scripted", "uncertainties": []}
    client = SimpleNamespace(models=SimpleNamespace(
        generate_content=lambda **kw: SimpleNamespace(usage_metadata=None, text=json.dumps(answer))))
    monkeypatch.setattr(modernize, "gateway_factory", lambda: GoogleGeminiGateway(
        model="scripted", client=client, attempts=1, cache_size=0))


def start(client, project, scenario, side="python", **body):
    return finished(client, client.post("/api/workflow-runs", json={
        "project_id": project, "side": side, "scenario_id": scenario,
        "datasets": {"DEMO.IN": INPUTS[scenario]}, **body}))


def parity(client, run, reference):
    return client.get(f"/api/workflow-runs/{run['id']}/parity", params={"reference_run_id": reference["id"]})


def repair(client, run, reference, sha=None):
    return client.post(f"/api/workflow-runs/{run['id']}/repair", json={
        "reference_run_id": reference["id"], "expected_candidate_sha256": sha or run["candidate_sha256"]})


def code(response):
    return response.status_code, response.json()["detail"]["code"]


def test_compare_repair_reverify_and_judge(client, monkeypatch, stand_in):
    project = import_project(client)
    broken = fx.python_modules() | {"TOTAL": DEFECT}
    python = {"large": start(client, project, "large", modules=broken)}
    python["small"] = start(client, project, "small", candidate_run_id=python["large"]["id"])
    # started as Connect does it, with no candidate: another candidate hash, same original execution
    cobol = {name: start(client, project, name, side="cobol") for name in INPUTS}

    found = parity(client, python["large"], cobol["large"]).json()
    assert (found["verdict"], found["first_divergence"], found["execution_mode"]) == (
        "mismatch", "TOTAL.RUN", "mock"), found
    step = found["steps"][1]
    assert step["role"] == "first_divergence" and step["differing"] == ["stdout", "dataset:DEMO.OUT"]
    assert step["reference"] == step["candidate"] == {"status": "completed", "return_code": 0}
    assert found["reference_candidate_sha256"] != found["candidate_sha256"] == python["large"]["candidate_sha256"]
    assert python["large"]["status"] == "completed"  # completed is not match
    assert parity(client, python["small"], cobol["small"]).json()["verdict"] == "match"

    refused = parity(client, python["large"], cobol["small"])
    assert code(refused) == (409, "incompatible_runs")
    assert refused.json()["detail"]["differing"] == ["scenario_sha256"]
    assert code(parity(client, cobol["large"], cobol["large"])) == (422, "invalid_reference")
    assert code(parity(client, python["large"], python["large"])) == (422, "invalid_reference")
    assert code(parity(client, python["large"], {"id": 999999})) == (404, "workflow_run_not_found")
    assert code(client.get(f"/api/workflow-runs/{python['large']['id']}/judgement")) == (409, "no_parent_candidate")

    model(monkeypatch, fx.python_modules()["TOTAL"])
    assert code(repair(client, python["large"], cobol["large"], "0" * 64)) == (409, "stale_candidate")
    assert code(repair(client, python["small"], cobol["small"])) == (409, "not_repairable")
    queued = repair(client, python["large"], cobol["large"])
    assert queued.status_code == 201, queued.text
    made = queued.json()
    assert (made["program"], made["step_id"], made["parent_run_id"]) == ("TOTAL", "TOTAL.RUN", python["large"]["id"])
    assert made["candidate_sha256"] != made["previous_candidate_sha256"] == python["large"]["candidate_sha256"]
    child = finished(client, SimpleNamespace(status_code=202, json=lambda: made, text=""))
    assert child["parent_run_id"] == python["large"]["id"] and child["origin"] == "generated"
    assert child["modules"]["FILTER"] == python["large"]["modules"]["FILTER"]  # the other module is untouched
    assert client.get(f"/api/workflow-runs/{python['large']['id']}").json() == python["large"]

    judged = lambda: client.get(f"/api/workflow-runs/{child['id']}/judgement").json()
    early = judged()  # the "small" scenario has not been run again
    assert (early["decision"], early["review_eligible"], early["all_scenarios_match"]) == ("incomplete", False, False)
    assert [(m["scenario_id"], m["candidate"], m["side"]) for m in early["missing"]] == [("small", "after", "python")]

    start(client, project, "small", candidate_run_id=child["id"])
    done = judged()
    assert (done["decision"], done["all_scenarios_match"], done["unresolved"]) == ("awaiting_review", True, []), done
    assert done["changed_programs"] == ["TOTAL"] and done["target_steps"] == ["TOTAL.RUN"]
    assert done["parent_candidate_sha256"] == python["large"]["candidate_sha256"]
    assert done["execution_mode"] == "mock" and done["review_eligible"] is False  # not real execution
    assert done["approval_supported"] is False and done["human_decision"] is None
    assert {s["before"]["verdict"] for s in done["scenarios"]} == {"match", "mismatch"}


def test_a_repair_that_leaves_a_difference_is_rejected_and_attempts_are_limited(client, monkeypatch, stand_in):
    project = import_project(client)
    run = start(client, project, "large", modules=fx.python_modules() | {"TOTAL": DEFECT})
    cobol = start(client, project, "large", side="cobol")
    model(monkeypatch, DEFECT + "# changed, still wrong\n")
    made = repair(client, run, cobol)
    finished(client, SimpleNamespace(status_code=202, json=made.json, text=made.text))
    judged = client.get(f"/api/workflow-runs/{made.json()['id']}/judgement").json()
    assert judged["decision"] == "rejected" and judged["target_still_differs"], judged
    assert judged["review_eligible"] is False and judged["unresolved"]
    monkeypatch.setenv("VERISHIFT_MAX_REPAIRS", "1")
    again = repair(client, run, cobol)
    assert code(again) == (409, "attempts_exhausted"), again.text

    model(monkeypatch, DEFECT)
    monkeypatch.delenv("VERISHIFT_MAX_REPAIRS")
    other = import_project(client)
    run = start(client, other, "large", modules=fx.python_modules() | {"TOTAL": DEFECT})
    refused = repair(client, run, start(client, other, "large", side="cobol"))
    assert code(refused) == (502, "invalid_proposal") and refused.json()["detail"]["error"] == "repair_unchanged"
