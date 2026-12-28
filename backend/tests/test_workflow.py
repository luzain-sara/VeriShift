"""Workflow intake, planning and translation with a scripted model. Nothing is executed."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.pipeline.intelligence import GoogleGeminiGateway, IntelligenceError
from app.pipeline.workflow import WorkflowRejected, prepare, translate_workflow, validate_plan
from app.pipeline.workflow_contracts import (Condition, Scenario, StepResult, WorkflowGraph,
                                             dependency_satisfied, evaluate_condition, step_status)
from app.schemas import ExecResult, ExecStatus

ROOT = Path(__file__).resolve().parents[2] / "samples" / "workflow" / "banking"
FILES = {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8") for p in ROOT.rglob("*.*")
         if p.suffix in (".cbl", ".jcl")}
GRAPH = json.loads((ROOT / "workflow.graph.json").read_text(encoding="utf-8"))
DDS = {"POSTTXN": ("TXNIN", "BALOUT", "REJOUT"), "REJLIST": ("REJIN",), "INTCALC": ("BALIN", "INTOUT"),
       "DAYRPT": ("INTIN", "RPTOUT")}


def graph(change=None) -> WorkflowGraph:
    data = json.loads(json.dumps(GRAPH))
    if change:
        change(data)
    return WorkflowGraph.model_validate(data)


class Model:
    """Answers each translation request with a stub naming the program's DDs."""
    def __init__(self, dds=DDS, unsupported=()):
        self.dds, self.unsupported, self.prompts = dds, list(unsupported), []
        self.models = SimpleNamespace(generate_content=self._generate)

    def _generate(self, **kw):
        self.prompts.append(kw["contents"])
        program = re.search(r"PROGRAM-ID\. (\w+)\.", kw["contents"]).group(1)
        source = "".join(f"open(env.get('DD_{dd}', '{dd}'))\n" for dd in self.dds[program])
        first = source.splitlines()[0]
        rule = {"id": "BR-1", "description": "d", "cobol_lines": [4], "python_lines": [], "condition": "c",
                "expected_behavior": "e", "python_first": first, "python_last": first}
        return SimpleNamespace(usage_metadata=None, text=json.dumps(
            {"explanation": program, "candidate": source, "rules": [rule],
             "unsupported_constructs": self.unsupported}))

    def gateway(self):
        return GoogleGeminiGateway(model="fake-model", client=self, attempts=1)


def test_the_plan_keeps_order_datasets_and_conditions():
    prepared = prepare(graph(), FILES)
    assert [s.step_id for s in prepared.plan.steps] == ["POSTJOB.POST", "POSTJOB.REJ", "INTJOB.INT", "RPTJOB.RPT"]
    assert prepared.plan.job_order == ("POSTJOB", "INTJOB", "RPTJOB")
    assert prepared.plan.steps[1].run_when == graph().jobs[0].steps[1].run_when
    assert {f.dd for f in prepared.files["POSTTXN"]} == set(DDS["POSTTXN"])
    for scenario in json.loads((ROOT / "scenarios.json").read_text(encoding="utf-8")):
        Scenario.model_validate(scenario)


def test_job_order_follows_dependencies_not_listing_order():
    prepared = prepare(graph(lambda g: g["jobs"].reverse()), FILES)
    assert prepared.plan.job_order == ("POSTJOB", "INTJOB", "RPTJOB")


@pytest.mark.parametrize("change, problem", [
    (lambda g: g["jobs"][1]["steps"][0].update(program="SORT", source_path=None), "no COBOL source"),
    (lambda g: g.update(unsupported=["PROC expansion"]), "parser: PROC"),
    (lambda g: g["dependencies"].pop(), "without a dependency"),
    (lambda g: g["dependencies"].append({"before": "RPTJOB", "after": "POSTJOB", "kind": "declared"}), "cycle"),
    (lambda g: g["datasets"][0].update(external=False), "no earlier producer"),
    (lambda g: g["jobs"][1]["steps"][0]["bindings"].pop(), "does not bind"),
    (lambda g: g["jobs"][1]["steps"][0]["bindings"][0].update(mode="out"), "bound as out"),
    (lambda g: g["datasets"][1].update(organization="sequential"), "reads it as line_sequential"),
    (lambda g: g["jobs"][0]["steps"][1]["run_when"]["not_of"].update(step="INTJOB.INT"), "not an earlier step"),
])
def test_an_unresolved_workflow_is_rejected_before_any_model_call(change, problem):
    with pytest.raises(WorkflowRejected, match=problem):
        prepare(graph(change), FILES)


@pytest.mark.parametrize("edit, problem", [
    (lambda s: (s[1], s[0], s[2], s[3]), "out of order"),
    (lambda s: (s[0], s[1], s[3], s[2]), "runs before"),
    (lambda s: (s[0], s[1], s[3]), "missing: INTJOB.INT"),
    (lambda s: (s[0], s[1].model_copy(update={"run_when": None}), s[2], s[3]), "condition changed"),
    (lambda s: (*s[:2], s[2].model_copy(update={"bindings": s[2].bindings[:1]}), s[3]), "bindings changed"),
])
def test_a_workflow_that_no_longer_preserves_the_original_is_refused(edit, problem):
    plan = prepare(graph(), FILES).plan
    with pytest.raises(WorkflowRejected, match=problem):
        validate_plan(graph(), plan.model_copy(update={"steps": edit(plan.steps)}))


def test_the_plan_carries_datasets_and_a_consistent_job_order():
    plan = prepare(graph(), FILES).plan
    assert plan.datasets == graph().datasets
    for update, problem in (({"datasets": ()}, "definitions changed"),
                            ({"job_order": plan.job_order[::-1]}, "job order")):
        with pytest.raises(WorkflowRejected, match=problem):
            validate_plan(graph(), plan.model_copy(update=update))


def test_a_job_waits_for_its_predecessor():
    edge = graph().dependencies[0]
    done = lambda status, rc=None: [StepResult(step_id="A.S", status=status, return_code=rc)]
    assert dependency_satisfied(edge, done("completed", 8)) and dependency_satisfied(edge, done("bypassed"))
    assert not dependency_satisfied(edge, done("abended")) and not dependency_satisfied(edge, [])
    limited = edge.model_copy(update={"max_return_code": 4})
    assert not dependency_satisfied(limited, done("completed", 8))


def test_each_program_is_translated_once_and_reused_only_when_unchanged():
    def twice(g):  # a second step running the same program on the same data
        step = json.loads(json.dumps(g["jobs"][2]["steps"][0]))
        step["id"] = "RPTJOB.AGAIN"
        step["bindings"][1].update(mode="mod")
        g["jobs"][2]["steps"].append(step)

    model, cache = Model(), {}
    candidate = translate_workflow(prepare(graph(twice), FILES), gemini=model.gateway(), cache=cache)
    assert len(model.prompts) == 4 and [m.reused for m in candidate.modules] == [False] * 4
    assert "workflow_context" in model.prompts[0] and "overrides any statement" in model.prompts[0]
    module = candidate.modules[0]
    assert module.rules[0].id == "POSTTXN:BR-1"
    assert module.rule_refs["POSTTXN:BR-1"][0].path == "src/POSTTXN.cbl"
    assert {r.kind for r in candidate.workflow_rules} == {"dataset_handoff", "condition", "job_order"}
    again = translate_workflow(prepare(graph(twice), FILES), gemini=model.gateway(), cache=cache)
    assert len(model.prompts) == 4 and all(m.reused for m in again.modules)
    assert again.candidate_sha256 == candidate.candidate_sha256
    changed = FILES | {"src/INTCALC.cbl": FILES["src/INTCALC.cbl"].replace(".0125", ".0150")}
    third = translate_workflow(prepare(graph(twice), changed), gemini=model.gateway(), cache=cache)
    assert len(model.prompts) == 5 and third.candidate_sha256 != candidate.candidate_sha256


def test_a_translation_that_drops_a_dataset_or_is_unsupported_is_refused():
    with pytest.raises(IntelligenceError) as refused:
        translate_workflow(prepare(graph(), FILES), gemini=Model(DDS | {"POSTTXN": ("TXNIN",)}).gateway())
    assert refused.value.code == "candidate_datasets"
    item = {"construct": "SORT", "line": 1, "note": "x"}
    with pytest.raises(WorkflowRejected, match="unsupported SORT"):
        translate_workflow(prepare(graph(), FILES), gemini=Model(unsupported=[item]).gateway())


def test_conditions_and_return_codes():
    bypass = graph().jobs[0].steps[1].run_when  # COND=(4,GT,POST)
    ran = lambda rc: {"POSTJOB.POST": StepResult(step_id="POSTJOB.POST", status="completed", return_code=rc)}
    assert [evaluate_condition(bypass, ran(rc)) for rc in (0, 4, 8)] == [False, True, True]
    assert not evaluate_condition(Condition(step="J.X", relation="eq", value=0), {})
    result = lambda **kw: ExecResult(test_case_id="s", status=ExecStatus.runtime_error, **kw)
    assert step_status(result(exit_code=4)) == ("completed", 4)
    assert step_status(result(exit_code=1, stderr="Traceback (most recent call last):"))[0] == "abended"
