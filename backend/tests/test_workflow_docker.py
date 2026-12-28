"""The banking workflow's COBOL in the real sandbox: DD names are the files each step reads and writes.
The chaining below is only a test harness; the runner is separate. Skipped unless Docker is reachable."""
import json

import pytest

from app.executor import sandbox
from app.pipeline.workflow import prepare
from app.pipeline.workflow_contracts import (StepResult, WorkflowCandidate, WorkflowExecution,
                                             evaluate_condition, step_status)
from app.pipeline.workflow_parity import compare_executions
from app.schemas import Language, TestCase
from tests.test_workflow import FILES, ROOT, graph

ok, why = sandbox.docker_available()
pytestmark = pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}")


def chain(scenario, language=Language.cobol, sources=None):
    prepared = prepare(graph(), FILES)
    sources = sources or {p.program: p.cobol_source for p in prepared.programs}
    data, results = dict(scenario["datasets"]), {}
    for step in prepared.plan.steps:
        if step.run_when and not evaluate_condition(step.run_when, results):
            continue
        case = TestCase(id=step.step_id,
                        files={b.dd: data[b.dataset] for b in step.bindings if b.mode in ("in", "inout")},
                        output_files=[b.dd for b in step.bindings if b.mode in ("out", "mod", "inout")])
        raw = sandbox.run_case(language, sources[step.program], case)
        status, code = step_status(raw)
        assert status == "completed", raw.stderr
        results[step.step_id] = StepResult(step_id=step.step_id, status=status, return_code=code,
                                           stdout=raw.stdout, outputs=raw.output_files,
                                           undecoded_sha256=raw.undecoded_sha256)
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


# Written by hand for this test. NOT Gemini output. INTCALC takes a rate so that a defect can be seeded.
_HEAD = "from decimal import Decimal, ROUND_HALF_UP\n"
PYTHON = {
    "POSTTXN": """import sys
rejected, out = [], []
for line in open('TXNIN').read().splitlines():
    kind, opening, amount = line[4], int(line[5:14]), int(line[14:23])
    if kind == 'D':
        opening += amount
    elif kind == 'W' and amount <= opening:
        opening -= amount
    else:
        rejected.append(line)
    out.append(f'{line[:4]}{opening:09d}')
open('BALOUT', 'w').write(''.join(x + '\\n' for x in out))
open('REJOUT', 'w').write(''.join(x + '\\n' for x in rejected))
sys.exit(4 if rejected else 0)
""",
    "REJLIST": "for line in open('REJIN').read().splitlines():\n    print('REJECTED|' + line[:5])\n",
    "INTCALC": _HEAD + """out = []
for line in open('BALIN').read().splitlines():
    cents = int(line[4:13])
    earned = int((cents * Decimal('RATE')).quantize(Decimal(1), ROUND_HALF_UP)) if cents > 100000 else 0
    out.append(f'{line[:4]}{cents + earned:09d}{earned:09d}')
open('INTOUT', 'w').write(''.join(x + '\\n' for x in out))
""",
    "DAYRPT": """rows = open('INTIN').read().splitlines()
total, interest = (sum(int(r[a:a + 9]) for r in rows) / 100 for a in (4, 13))
open('RPTOUT', 'w').write(f'TOTAL|{len(rows):04d}|{total:12.2f}|{interest:12.2f}\\n')
print(f'ACCOUNTS|{len(rows):04d}')
""",
}


def execution(side, data_and_results):
    data, results = data_and_results
    plan = prepare(graph(), FILES).plan
    steps = tuple(results.get(s.step_id) or StepResult(step_id=s.step_id, status="bypassed") for s in plan.steps)
    written = {b.dataset for s in plan.steps for b in s.bindings if b.mode == "out"}
    return WorkflowExecution(scenario_id="s", side=side, candidate_sha256="c", steps=steps,
                             order=tuple(results), final_datasets={n: data[n] for n in written if n in data})


@pytest.mark.parametrize("rate, verdict, first", [("0.0125", "match", None), ("0.0150", "mismatch", "INTJOB.INT")])
def test_real_executions_are_compared_job_by_job(rate, verdict, first):
    scenario = json.loads((ROOT / "scenarios.json").read_text(encoding="utf-8"))[1]   # one rejection
    sources = PYTHON | {"INTCALC": PYTHON["INTCALC"].replace("RATE", rate)}
    plan = prepare(graph(), FILES).plan
    candidate = WorkflowCandidate(plan=plan, programs=(), modules=(), candidate_sha256="c")
    result = compare_executions(candidate, execution("cobol", chain(scenario)),
                                execution("python", chain(scenario, Language.python, sources)))
    assert (result.verdict, result.first_divergence) == (verdict, first), result
    if first:
        assert [s.role for s in result.steps] == [None, None, "first_divergence", "propagated"]
