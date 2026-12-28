"""The banking workflow's COBOL in the real sandbox: DD names are the files each step reads and writes.
The chaining below is only a test harness; the runner is separate. Skipped unless Docker is reachable."""
import json

import pytest

from app.executor import sandbox
from app.pipeline.workflow import prepare
from app.pipeline.workflow_contracts import StepResult, evaluate_condition, step_status
from app.schemas import Language, TestCase
from tests.test_workflow import FILES, ROOT, graph

ok, why = sandbox.docker_available()
pytestmark = pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}")


def chain(scenario):
    prepared = prepare(graph(), FILES)
    sources = {p.program: p.cobol_source for p in prepared.programs}
    data, results = dict(scenario["datasets"]), {}
    for step in prepared.plan.steps:
        if step.run_when and not evaluate_condition(step.run_when, results):
            continue
        case = TestCase(id=step.step_id,
                        files={b.dd: data[b.dataset] for b in step.bindings if b.mode in ("in", "inout")},
                        output_files=[b.dd for b in step.bindings if b.mode in ("out", "mod", "inout")])
        raw = sandbox.run_case(Language.cobol, sources[step.program], case)
        status, code = step_status(raw)
        assert status == "completed", raw.stderr
        results[step.step_id] = StepResult(step_id=step.step_id, status=status, return_code=code,
                                           stdout=raw.stdout)
        data.update({b.dataset: raw.output_files[b.dd] for b in step.bindings if b.dd in raw.output_files})
    return data, results


@pytest.mark.parametrize("name, ran, total", [
    ("all-accepted", 3, "TOTAL|0002|     3290.63|       40.63"),
    ("one-rejected", 4, "TOTAL|0002|     1112.51|       12.50"),
])
def test_datasets_and_conditions_flow_between_the_jobs(name, ran, total):
    scenarios = {s["id"]: s for s in json.loads((ROOT / "scenarios.json").read_text(encoding="utf-8"))}
    data, results = chain(scenarios[name])
    assert len(results) == ran
    assert data["BANK.DAILY.RPT"].rstrip() == total
