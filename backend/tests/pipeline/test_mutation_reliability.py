"""How mutants are classified, counted and rescored. Scripted mock results; nothing runs on the host."""
import pytest

from app.reports import ComparisonPolicy
from app.schemas import ExecuteResponse, ExecResult
from app.pipeline.contracts import Budget
from app.pipeline.verification import verify
from app.pipeline.mutation import (MutationPlan, _score_plans, accounting, is_partial, mutate,
                                   retest_mutations)
from tests.pipeline.test_mutation import SOURCE, baseline, cases, rules

POLICY = ComparisonPolicy()


def plans(count):
    return [MutationPlan(f"M{i}", "scripted", ("R4",), 2, 0, "scripted", f"# mutant {i}\n") for i in range(count)]


class Scripted:
    """outcomes[(source, day)] is "diff" or an execution status; anything unlisted matches SOURCE."""
    def __init__(self, outcomes=None):
        self.outcomes, self.requests = outcomes or {}, []

    def __call__(self, request, *, budget):
        budget.reserve(executions=len(request.test_cases))
        self.requests.append((request.source, [case.id for case in request.test_cases]))
        results = []
        for case in request.test_cases:
            day = int(case.id[1:])
            what = self.outcomes.get((request.source, day), "same")
            status = what if what in ("infra_error", "timeout", "runtime_error", "compile_error") else "ok"
            output = "500" if day > 30 else "0"
            results.append(ExecResult(test_case_id=case.id, status=status, exit_code=0 if status == "ok" else 1,
                                      stdout="other" if what == "diff" else output,
                                      truncated=what == "truncated", execution_mode="mock"))
        return ExecuteResponse(language=request.language, results=results)


def score(suite, outcomes, count=1, budget=None):
    return _score_plans(SOURCE, plans(count), suite, baseline=baseline(suite), execute=Scripted(outcomes),
                        policy=POLICY, budget=budget or Budget(), unresolved=[])


def rescore(first, old, suite, outcomes, *, budget=None, runtime=None, new_baseline=None):
    runtime = runtime or Scripted(outcomes)
    return retest_mutations(SOURCE, first, suite, baseline=new_baseline or baseline(suite), execute=runtime,
                            policy=POLICY, budget=budget or Budget(), previous_cases=old,
                            previous_baseline=baseline(old)), runtime


def scripted(first=(), second=()):
    source = plans(1)[0].source
    return {(source, day): what for day, what in (*zip((10, 40), first), *zip((30,), second))}


@pytest.mark.parametrize("outcomes, status", [
    (("diff", "infra_error"), "killed"), (("diff", "truncated"), "killed"), (("diff", "timeout"), "killed"),
    (("diff", "runtime_error"), "killed"), (("diff", "compile_error"), "killed"),
    (("runtime_error", "same"), "invalid"), (("runtime_error", "runtime_error"), "invalid"),
    (("compile_error", "compile_error"), "invalid"), (("timeout", "same"), "timeout"),
    (("runtime_error", "timeout"), "timeout"), (("same", "same"), "survived"),
    (("infra_error", "same"), None), (("same", "truncated"), None), (("runtime_error", "infra_error"), None),
])
def test_a_confirmed_difference_counts_and_a_failure_never_does(outcomes, status):
    result = score(cases(10, 40), scripted(outcomes))
    if status is None:  # not scoreable: neither killed nor survived
        assert result.report.total == 0 and result.report.score is None
        assert result.inconclusive == ("M0",) and is_partial(result)
        return
    [mutant] = result.report.mutants
    assert mutant.status == status and not is_partial(result)
    assert mutant.killed_by == (["T10"] if status == "killed" else [])


def test_runtime_failures_are_counted_apart_from_compile_failures():
    first, second = (p.source for p in plans(2))
    result = score(cases(10, 40), {(first, 10): "runtime_error", (second, 10): "compile_error"}, count=2)
    assert result.report.invalid == 2 and result.crashed == {"M0": ("T10",)}
    summary, note = accounting(result)
    assert "invalid_compile=1 invalid_runtime=1" in summary and summary.startswith("Mutation analysis:")
    assert note.startswith("M0: runtime failure on T10")


def test_untested_mutants_are_reported_and_never_as_survivors():
    result = score(cases(10, 40), {}, count=4, budget=Budget(max_executions=2))
    assert (result.report.total, result.report.survived, result.untested) == (1, 1, ("M1", "M2", "M3"))
    summary = accounting(result)[0]
    assert summary.startswith("PARTIAL mutation analysis: planned=4 evaluated=1 ")
    assert "untested=3" in summary and "not a complete mutation score" in summary


OUTCOMES = ("same", "diff", "timeout", "runtime_error", "compile_error")


@pytest.mark.parametrize("before", OUTCOMES)
@pytest.mark.parametrize("after", OUTCOMES)
def test_rescoring_only_the_added_cases_agrees_with_running_everything(before, after):
    old, suite = cases(10, 40), cases(10, 40, 30)
    outcomes = scripted((before, "same"), (after,))
    reused, runtime = rescore(score(old, outcomes), old, suite, outcomes)
    full = score(suite, outcomes)
    assert reused.report.mutants[0].status == full.report.mutants[0].status
    assert reused.report.score == full.report.score and reused.crashed.keys() == full.crashed.keys()
    assert [ran for _, ran in runtime.requests] == ([] if before == "diff" else [["T30"]])


def test_a_rescoring_that_cannot_finish_keeps_every_earlier_result():
    old, suite = cases(10, 40), cases(10, 40, 30)
    first, second = (p.source for p in plans(2))
    killing = {(first, 10): "diff", (second, 30): "diff"}
    before = score(old, killing, count=2)
    after, runtime = rescore(before, old, suite, killing, budget=Budget(max_executions=0))
    assert [m.status for m in after.report.mutants] == ["killed", "survived"]
    assert after.report.score == before.report.score and not runtime.requests
    assert after.not_rescored == ("M1",) and is_partial(after)
    assert "not rescored" in accounting(after)[-1]
    # The next rescoring runs that mutant on the whole suite, not only on what is newest.
    again, runtime = rescore(after, suite, cases(10, 40, 30, 31), killing)
    assert runtime.requests == [(second, ["T10", "T40", "T30", "T31"])]
    assert [m.status for m in again.report.mutants] == ["killed", "killed"] and not is_partial(again)


def test_changed_candidate_output_rescores_everything():
    old, suite = cases(10, 40), cases(10, 40, 30)
    changed = baseline(suite)
    changed.cases[0].python.stdout = changed.cases[0].cobol.stdout = "0 "
    _, runtime = rescore(score(old, {}), old, suite, {}, new_baseline=changed)
    assert [ran for _, ran in runtime.requests] == [["T10", "T40", "T30"]]


@pytest.mark.parametrize("killed, complete", [(0, False), (30, True)])
def test_rescoring_forty_mutants_in_one_shared_default_budget(killed, complete):
    """Baseline, first pass, reverification and rescoring all draw on the same 500 executions."""
    old, suite, budget = cases(*range(25, 35)), cases(*range(25, 37)), Budget()
    outcomes = {(p.source, 25): "diff" for p in plans(40)[:killed]}
    runtime = Scripted(outcomes)
    first_baseline = verify("ref", SOURCE, old, execute=runtime, policy=POLICY, budget=budget)
    first = _score_plans(SOURCE, plans(40), old, baseline=first_baseline, execute=runtime, policy=POLICY,
                         budget=budget, unresolved=[])
    final = verify("ref", SOURCE, suite, execute=runtime, policy=POLICY, budget=budget)
    after = retest_mutations(SOURCE, first, suite, baseline=final, execute=runtime, policy=POLICY, budget=budget,
                             previous_cases=old, previous_baseline=first_baseline)
    assert after.report.total == 40 and after.report.score == first.report.score == killed / 40
    assert is_partial(after) is not complete
    # 20 + 400 + 24, then two added cases for each mutant still unkilled: 28 of 40 fit when all survive
    assert len(after.not_rescored) == (0 if complete else 12)
    assert set(after.not_rescored) <= {m.id for m in after.report.mutants if m.status == "survived"}


def test_generated_plans_cut_short_by_the_budget_are_all_listed():
    suite = cases(10, 40)
    result = mutate(SOURCE, rules(), suite, baseline=baseline(suite), execute=Scripted(), policy=POLICY,
                    budget=Budget(max_executions=2))
    assert result.report.total == 1 and len(result.untested) == 2
