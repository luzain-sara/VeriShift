"""Workflow repair with a scripted model, from hand-written execution records. Nothing is executed."""
import json
from types import SimpleNamespace

import pytest

from app.pipeline.contracts import Budget, source_sha256
from app.pipeline.intelligence import GoogleGeminiGateway, IntelligenceError
from app.pipeline.workflow import prepare
from app.pipeline.workflow_contracts import ProgramModule, WorkflowCandidate
from app.pipeline.workflow_parity import compare_executions
from app.pipeline.workflow_repair import judge, repair, repair_record
from app.pipeline.workflow_studio import studio_view
from tests.test_workflow import DDS, FILES, graph
from tests.test_workflow_parity import execution

PREPARED = prepare(graph(), FILES)
INPUTS = {"BANK.DAILY.TXN": "A001D000100000000050000\n"}


def python(program, extra=""):
    return "".join(f"open(env.get('DD_{dd}', '{dd}'))\n" for dd in DDS[program]) + extra


def candidate():
    modules = tuple(ProgramModule(
        program=p.program, python_source=python(p.program), explanation="x", rules=(), rule_refs={},
        cobol_sha256=p.cobol_sha256, python_sha256=source_sha256(python(p.program)), translation_key="k")
        for p in PREPARED.programs)
    return WorkflowCandidate(plan=PREPARED.plan, programs=PREPARED.programs, modules=modules,
                             candidate_sha256=WorkflowCandidate.revision(PREPARED.plan, modules))


def failing(subject, changes):
    runs = [execution(side, **(changes if side == "python" else {})).model_copy(
        update={"candidate_sha256": subject.candidate_sha256}) for side in ("cobol", "python")]
    return compare_executions(subject, *runs), *runs


def gemini(answer):
    prompts = []
    def generate(**kw):
        prompts.append(kw["contents"])
        return SimpleNamespace(usage_metadata=None, text=json.dumps({"candidate": answer, "reason": "fix"}))
    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    return GoogleGeminiGateway(model="fake-model", client=client, attempts=1), prompts


WRONG = {"INT": {"outputs": {"INTOUT": "wrong\n"}}}


def test_only_the_first_divergent_module_changes_and_the_old_candidate_stays():
    subject = candidate()
    gateway, prompts = gemini(python("INTCALC", "# fixed\n"))
    made = repair(subject, *failing(subject, WRONG), INPUTS, gemini=gateway, budget=Budget())
    assert (made.step_id, made.program) == ("INTJOB.INT", "INTCALC")
    changed = [m.program for m, old in zip(made.candidate.modules, subject.modules) if m != old]
    assert changed == ["INTCALC"] and made.candidate.candidate_sha256 != subject.candidate_sha256
    assert made.evidence["expected"]["outputs"] == {"INTOUT": "BANK.DAILY.INT\n"}
    assert made.evidence["inputs"] == {"BALIN": "BANK.DAILY.BAL\n"}
    assert "overrides any statement" in prompts[0] and "DD_<name>" in prompts[0]
    record = repair_record(subject, made, [failing(subject, WRONG)[0]], [failing(made.candidate, {})[0]])
    assert record["python_after"].endswith("# fixed\n") and record["judgement"]["decision"] == "awaiting_review"
    view = studio_view(subject, [failing(subject, WRONG)], record)
    assert view["summary"]["scenarios"]["mismatch"] == 1 and json.dumps(view)


@pytest.mark.parametrize("changes, answer, code", [
    ({}, python("INTCALC", "# x\n"), "repair_evidence"),
    ({"POST": {"truncated": True}, **WRONG}, python("INTCALC", "# x\n"), "repair_evidence"),
    (WRONG, python("INTCALC"), "repair_unchanged"),
    (WRONG, "open('INTOUT')\n", "candidate_datasets"),
])
def test_a_repair_without_evidence_or_that_drops_a_dataset_is_refused(changes, answer, code):
    subject = candidate()
    with pytest.raises(IntelligenceError) as refused:
        repair(subject, *failing(subject, changes), INPUTS, gemini=gemini(answer)[0], budget=Budget())
    assert refused.value.code == code


def test_a_failed_or_regressive_repair_is_rejected_and_a_good_one_still_waits_for_a_person():
    subject = candidate()
    good, bad = failing(subject, {})[0], failing(subject, WRONG)[0]
    assert judge("INTJOB.INT", [bad], [bad])["decision"] == "rejected"
    assert judge("INTJOB.INT", [bad], [])["decision"] == "rejected"
    assert judge("INTJOB.INT", [bad], [good])["decision"] == "awaiting_review"
    worse = failing(subject, {"POST": {"stdout": "x"}})[0]
    assert judge("INTJOB.INT", [bad], [worse])["regressions"]
