"""Backend-facing entry points tested with existing deterministic core doubles only."""
import pytest

from app.pipeline.contracts import Budget
from app.pipeline.integration import PipelineService
from app.pipeline.orchestration import PipelineConflict, initial_modernization, reverify_candidate
from app.pipeline.testing import ScriptedGemini
from test_core_integration import SyntheticLoanRuntime, candidate_source
from test_orchestration import setup_run


def test_initial_entry_refuses_to_replace_persisted_candidate():
    store, _ = setup_run(candidate=candidate_source(30))
    before = store.get(1).model_dump(mode='json')
    gateway, runtime = ScriptedGemini([]), SyntheticLoanRuntime(30)
    with pytest.raises(PipelineConflict, match='no existing'):
        initial_modernization(1, store=store, gemini=gateway, execute=runtime, budget=Budget())
    assert store.get(1).model_dump(mode='json') == before
    assert not gateway.prompts and not runtime.requests


@pytest.mark.parametrize('candidate', [None, '', '   '])
def test_reverify_entry_requires_a_nonempty_persisted_candidate(candidate):
    store, _ = setup_run(candidate=candidate)
    before = store.get(1).model_dump(mode='json')
    gateway, runtime = ScriptedGemini([]), SyntheticLoanRuntime(30)
    with pytest.raises(PipelineConflict, match='nonempty'):
        reverify_candidate(1, store=store, gemini=gateway, execute=runtime, budget=Budget())
    assert store.get(1).model_dump(mode='json') == before
    assert not gateway.prompts and not runtime.requests


def test_bound_background_callbacks_persist_and_use_fresh_shared_budgets():
    store, gateway = setup_run()
    runtime, budgets = SyntheticLoanRuntime(30), []
    def fresh_budget():
        budget = Budget(max_api_calls=1, max_tokens=16000, max_mutants=1,
                        max_proposals=6, max_executions=100)
        budgets.append(budget)
        return budget
    service = PipelineService(store=store, gemini=gateway, execute=runtime, budget_factory=fresh_budget)
    assert not gateway.prompts and not runtime.requests  # Dependency binding has no startup side effects.
    assert service.on_initial_run(1) is None
    initial = store.get(1)
    assert initial.status == 'completed' and initial.progress.stage == 'awaiting_review'
    assert initial.evidence['mutation']['killed'] == 1
    source = initial.python_source
    assert service.on_candidate_edit(1) is None
    assert store.get(1).python_source == source
    assert store.get(1).status == 'completed'
    assert len(budgets) == 2 and budgets[0] is not budgets[1]
    assert budgets[0].used['api_calls'] == 1 and budgets[1].used.get('api_calls', 0) == 0
    assert budgets[0].used['executions'] > 0 and budgets[1].used['executions'] > 0
    assert service.gemini is gateway and service.execute is runtime
    assert len(gateway.prompts) == 1


def test_service_result_methods_return_public_reports():
    store, _ = setup_run(candidate=candidate_source(30))
    service = PipelineService(store=store, gemini=ScriptedGemini([]), execute=SyntheticLoanRuntime(30),
                              budget_factory=lambda: Budget(max_mutants=0))
    evidence = service.reverify_candidate(1)
    assert evidence.run_id == 1 and evidence.execution_mode == 'mock'
    assert store.get(1).evidence == evidence.model_dump(mode='json')


def test_callback_propagates_busy_conflict_without_overwriting_run():
    store, _ = setup_run(candidate=candidate_source(30))
    store.runs[1].status = 'running'
    service = PipelineService(store=store, gemini=ScriptedGemini([]), execute=SyntheticLoanRuntime(30))
    with pytest.raises(PipelineConflict, match='already running'):
        service.on_candidate_edit(1)
    assert store.get(1).status == 'running'
