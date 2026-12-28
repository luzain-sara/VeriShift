"""Workflow mutation and targeted tests in the real sandbox. The Python is HAND-WRITTEN, not AI output,
and the chaining is the test harness of test_workflow_docker, not the production runner."""
import json
from types import SimpleNamespace

import pytest

from app.executor import sandbox
from app.pipeline.contracts import RuleContract, source_sha256
from app.pipeline.verification import BatchExecutor
from app.pipeline.workflow import prepare
from app.pipeline.workflow_assurance import assure, boundary_scenarios, is_defect
from app.pipeline.workflow_contracts import ProgramModule, Scenario, WorkflowCandidate
from app.pipeline_runtime.executor import SandboxExecutor
from tests.test_workflow import FILES, ROOT, graph
from tests.test_workflow_docker import PYTHON, chain, execution

PREPARED = prepare(graph(), FILES)
SCENARIOS = [Scenario.model_validate(s) for s in json.loads((ROOT / "scenarios.json").read_text(encoding="utf-8"))]


def candidate(rate="0.0125"):
    python = PYTHON | {"INTCALC": PYTHON["INTCALC"].replace("RATE", rate)}
    modules = []
    for source in PREPARED.programs:
        text = python[source.program]
        rules = ()
        if source.program == "INTCALC":  # the threshold line, so that its mutants carry a rule
            at = next(n for n, line in enumerate(text.splitlines(), 1) if "> 100000" in line)
            rules = (RuleContract(id="INTCALC:BR-1", description="interest above 1000.00", cobol_lines=(1,),
                                  python_lines=(at,), condition="balance > 1000.00", expected_behavior="interest"),)
        modules.append(ProgramModule(
            program=source.program, python_source=text, explanation="hand-written", rules=rules,
            rule_refs={r.id: () for r in rules}, cobol_sha256=source.cobol_sha256,
            python_sha256=source_sha256(text), translation_key="hand-written"))
    return WorkflowCandidate(plan=PREPARED.plan, programs=PREPARED.programs, modules=tuple(modules),
                             candidate_sha256=WorkflowCandidate.revision(PREPARED.plan, modules))


def test_boundaries_come_from_record_fields_and_compared_constants():
    base = Scenario(id="b", datasets={"BANK.DAILY.TXN": "A001D000100000000050000\n"})
    made = boundary_scenarios(candidate(), base)
    # TXN records are 23 characters: POSTTXN compares TXN-KIND with D and W
    assert {s.datasets["BANK.DAILY.TXN"][4] for s in made} == {"W", "Z"} and len(made) == 2
    assert all(s.origin == "generated" and s.description for s in made)


ok, why = sandbox.docker_available()


def run_original(scenario):
    return execution("cobol", chain({"datasets": scenario.datasets}))


@pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}")
def test_defects_and_surviving_mutants_stay_separate():
    runs = [(SCENARIOS[0], run_original(SCENARIOS[0]))]
    execute = BatchExecutor(SandboxExecutor())
    good = assure(candidate(), runs, execute=execute, run_original=run_original,
                  proposals=boundary_scenarios(candidate(), SCENARIOS[0]))
    assert not good["behavioural_defects"] and good["score_before"]["total"] > 0
    assert good["score_after"]["killed"] >= good["score_before"]["killed"]
    assert good["surviving_mutants"] == [m["id"] for m in good["mutants"] if m["status"] == "survived"]
    assert any(m["rule_ids"] == ["INTCALC:BR-1"] and m["jobs"] == ["INTJOB"] for m in good["mutants"])

    assert good["boundary_inputs"] and all(r.get("outcome") for r in good["boundary_inputs"])
    bad = assure(candidate("0.0150"), runs, execute=execute)
    assert [d["program"] for d in bad["behavioural_defects"]] == ["INTCALC"]
    assert not any(m["program"] == "INTCALC" for m in bad["mutants"]) and not bad["complete"]


@pytest.mark.parametrize("verdict, status, defect", [
    ("mismatch", "ok", True), ("python_error", "runtime_error", True), ("python_error", "compile_error", True),
    ("python_error", "timeout", False), ("cobol_error", "ok", False), ("infra_error", "infra_error", False),
    ("truncated", "ok", False), ("unavailable", "ok", False)])
def test_only_behaviour_that_is_known_to_differ_is_a_defect(verdict, status, defect):
    found = SimpleNamespace(verdict=verdict, python=SimpleNamespace(status=SimpleNamespace(value=status)))
    assert is_defect(found) is defect
