"""Parity of two recorded workflow executions. Results here are written by hand; nothing is executed."""
import pytest

from app.pipeline.workflow import prepare
from app.pipeline.workflow_contracts import StepResult, WorkflowCandidate, WorkflowExecution
from app.pipeline.workflow_parity import compare_executions, summarize
from tests.test_workflow import FILES, graph

PLAN = prepare(graph(), FILES).plan
POST, REJ, INT, RPT = (s.step_id for s in PLAN.steps)
CANDIDATE = WorkflowCandidate(plan=PLAN, programs=(), modules=(), candidate_sha256="c")


def execution(side, **changes) -> WorkflowExecution:
    """A run of the banking workflow in which REJ is bypassed. `changes` are per step name."""
    steps = []
    for planned in PLAN.steps:
        name = planned.step_id.split(".")[1]
        data = {"step_id": planned.step_id, "status": "bypassed" if name == "REJ" else "completed",
                "return_code": None if name == "REJ" else 0, "execution_mode": "mock",
                "outputs": {} if name == "REJ" else
                {b.dd: f"{b.dataset}\n" for b in planned.bindings if b.mode == "out"}}
        steps.append(StepResult(**data | changes.get(name, {})))
    by = {s.step_id: s for s in steps}
    final = {b.dataset: by[p.step_id].outputs[b.dd] for p in PLAN.steps for b in p.bindings
             if b.mode == "out" and b.dd in by[p.step_id].outputs}
    return WorkflowExecution(scenario_id="s1", side=side, candidate_sha256="c", steps=tuple(steps),
                             order=tuple(s.step_id for s in steps if s.status not in ("bypassed", "not_executed")),
                             final_datasets=final)


def compare(cobol=None, python=None):
    return compare_executions(CANDIDATE, execution("cobol", **cobol or {}), execution("python", **python or {}))


def test_identical_runs_match():
    result = compare()
    assert (result.verdict, result.order_preserved, result.first_divergence) == ("match", True, None)
    assert set(result.final_datasets.values()) == {"match"}
    assert summarize(PLAN, [result])["jobs"]["POSTJOB"] == {"match": 1, "mismatch": 0, "inconclusive": 0}


def test_the_first_difference_is_named_and_later_ones_are_propagated():
    result = compare(python={"POST": {"outputs": {"BALOUT": "wrong\n", "REJOUT": "BANK.DAILY.REJ\n"}},
                             "INT": {"outputs": {"INTOUT": "wrong\n"}},
                             "RPT": {"outputs": {"RPTOUT": "wrong\n"}}})
    assert (result.verdict, result.first_divergence) == ("mismatch", POST)
    assert [s.role for s in result.steps] == ["first_divergence", None, "propagated", "propagated"]
    assert result.steps[0].differing == ("dataset:BANK.DAILY.BAL",)
    assert result.final_datasets["BANK.DAILY.REJ"] == "match"


def test_an_unrelated_later_difference_is_its_own_candidate():
    result = compare(python={"INT": {"stdout": "x"}, "RPT": {"stdout": "y"}})  # stdout reaches nothing
    assert [s.role for s in result.steps] == [None, None, "first_divergence", "root_cause_candidate"]
    result = compare(python={"INT": {"return_code": 4}, "RPT": {"stdout": "y"}})  # the job gate does
    assert result.steps[3].role == "propagated"
    result = compare(python={"POST": {"stdout": "x"}, "REJ": {"status": "completed", "return_code": 0}})
    assert result.steps[1].role == "root_cause_candidate" and result.order_preserved is False


@pytest.mark.parametrize("python", [
    {"INT": {"status": "timeout", "return_code": None, "outputs": {}}},
    {"INT": {"status": "not_executed", "return_code": None, "outputs": {}}},
    {"INT": {"truncated": True}},
])
def test_what_did_not_finish_is_never_a_match(python):
    result = compare(python=python)
    assert result.verdict == "inconclusive" and result.steps[2].verdict == "inconclusive"
    assert result.final_datasets["BANK.DAILY.INT"] == "inconclusive"
    assert summarize(PLAN, [result])["scenarios"]["match"] == 0


def test_return_codes_crashes_and_hidden_bytes_are_differences():
    assert compare(python={"INT": {"return_code": 4}}).steps[2].differing == ("return_code",)
    assert compare(python={"INT": {"status": "abended", "return_code": 1}}).steps[2].differing == ("status",)
    same = {"INTOUT": "\ufffd"}
    hidden = compare(cobol={"INT": {"outputs": same, "undecoded_sha256": {"file:INTOUT": "a"}}},
                     python={"INT": {"outputs": same, "undecoded_sha256": {"file:INTOUT": "b"}}})
    assert hidden.steps[2].verdict == "mismatch"
    unknown = compare(cobol={"INT": {"outputs": same}}, python={"INT": {"outputs": same}})
    assert unknown.steps[2].verdict == "inconclusive"


def test_executions_that_cannot_be_compared_are_refused():
    cobol, python = execution("cobol"), execution("python")
    for bad in (python.model_copy(update={"candidate_sha256": "other"}),
                python.model_copy(update={"steps": python.steps[:-1]}), cobol):
        with pytest.raises(ValueError):
            compare_executions(CANDIDATE, cobol, bad)
    stale = [e.model_copy(update={"candidate_sha256": "old"}) for e in (cobol, python)]
    with pytest.raises(ValueError):
        compare_executions(CANDIDATE, *stale)


def test_partial_or_missing_final_data_is_inconclusive():
    result = compare(python={"INT": {"status": "timeout", "return_code": None, "outputs": {"INTOUT": "BA"}}})
    assert result.verdict == "inconclusive" and result.first_divergence is None
    gone = [execution(side).model_copy(update={"final_datasets": {}}) for side in ("cobol", "python")]
    assert compare_executions(CANDIDATE, *gone).verdict == "inconclusive"


def test_the_same_wrong_order_on_both_sides_is_not_preserved():
    swapped = [execution(side).model_copy(update={"order": (INT, POST, RPT)}) for side in ("cobol", "python")]
    result = compare_executions(CANDIDATE, *swapped)
    assert (result.order_preserved, result.verdict) == (False, "mismatch")


def test_differences_after_an_abend_or_an_unproven_step_are_propagated():
    crashed = compare(python={"POST": {"status": "abended", "return_code": 1, "outputs": {}},
                              "REJ": {"status": "completed", "return_code": 0}})
    assert crashed.steps[1].role == "propagated"
    unproven = compare(python={"POST": {"stdout": "x"}, "INT": {"truncated": True}, "RPT": {"stdout": "y"}})
    assert unproven.steps[3].role == "propagated"
