"""Coordinator/review tests use only synthetic Gemini responses and mock runtime."""
import pytest

from app.schemas import ExecuteResponse, ExecResult, Run
from app.pipeline.contracts import Budget, BudgetExceeded, source_sha256
from app.pipeline.orchestration import PipelineConflict, run_pipeline
from app.pipeline.review import build_review_report
from app.pipeline.testing import MemoryRunStore, ScriptedGemini
from test_core_integration import SyntheticLoanRuntime, candidate_source, quoted


def setup_run(*, candidate=None, days=(10, 60), mapped=True):
    from app.schemas import TestCase
    from app.pipeline.contracts import RuleContract
    source = candidate_source(30)
    rule = RuleContract(id='R-PENALTY', description='Synthetic overdue fee', cobol_lines=(1,),
                        python_lines=(4,), condition='days > 30', expected_behavior='500 fee', variables=('days',))
    metadata = rule.model_dump(mode='json')
    if mapped:
        metadata['candidate_sha256'] = source_sha256(candidate or source)
    run = Run(id=1, name='MOCK pipeline', cobol_source='* Synthetic reference\n', python_source=candidate,
              business_rules=[metadata] if candidate else None,
              test_cases=[TestCase(id=f'I{d}', stdin=f'L001|100.00|5.00|{d}\nEND\n', origin='initial') for d in days],
              status='pending', created_at='2026-12-12T00:00:00Z')
    gemini = ScriptedGemini([{'explanation': 'Synthetic modernization, not measured Gemini output.',
                             'candidate': source, 'rules': [quoted(rule.model_dump(mode='json'), source)]}])
    return MemoryRunStore([run]), gemini


def run_complete():
    store, gemini = setup_run()
    budget = Budget(max_api_calls=1, max_tokens=16000, max_mutants=3, max_proposals=30, max_executions=200)
    evidence = run_pipeline(1, store=store, gemini=gemini, execute=SyntheticLoanRuntime(30), budget=budget)
    return store, evidence, budget


def test_coordinator_complete_loop_rescores_without_new_generation():
    store, evidence, budget = run_complete()
    persisted = store.get(1)
    assert persisted.status == 'completed'
    assert persisted.progress.stage == 'awaiting_review'
    assert persisted.python_source == candidate_source(30)
    assert evidence.verification.matched == len(persisted.test_cases)
    assert evidence.mutation.killed == 3 and evidence.mutation.survived == 0
    assert any(g.accepted for g in evidence.generated_tests)
    assert evidence.final_decision is None and evidence.execution_mode == 'mock'
    assert budget.used['mutants'] == 3 and budget.used['api_calls'] == 1
    assert persisted.business_rules[0]['candidate_sha256'] == source_sha256(persisted.python_source)
    assert any('MOCK' in message for message in evidence.limitations)


def test_human_candidate_is_reverified_without_translation():
    store, _ = setup_run(candidate=candidate_source(30))
    gemini = ScriptedGemini([])
    result = run_pipeline(1, store=store, gemini=gemini, execute=SyntheticLoanRuntime(30),
                          budget=Budget(max_mutants=1, max_executions=100))
    assert result.verification.mismatched == 0 and not gemini.prompts


def test_baseline_candidate_defect_is_reviewable_without_mutation():
    store, _ = setup_run(candidate=candidate_source(31), days=(31,))
    result = run_pipeline(1, store=store, gemini=ScriptedGemini([]), execute=SyntheticLoanRuntime(30), budget=Budget())
    assert result.verification.mismatched == 1 and result.mutation is None
    assert store.get(1).status == 'completed'
    assert build_review_report(store.get(1))['verification']['mismatched'] == 1


def test_infrastructure_failure_is_failed_evidence_never_success():
    store, _ = setup_run(candidate=candidate_source(30))
    def unavailable(request, *, budget):
        budget.reserve(executions=len(request.test_cases))
        return ExecuteResponse(language=request.language,
            results=[ExecResult(test_case_id=c.id, status='infra_error', execution_mode='mock') for c in request.test_cases])
    result = run_pipeline(1, store=store, gemini=ScriptedGemini([]), execute=unavailable, budget=Budget())
    assert result.verification.errored == 2 and result.mutation is None
    assert store.get(1).status == 'failed'
    assert not build_review_report(store.get(1))['ready_for_human_review']


def test_exhaustion_before_evidence_never_invents_execution_mode():
    store, _ = setup_run(candidate=candidate_source(30))
    with pytest.raises(BudgetExceeded):
        run_pipeline(1, store=store, gemini=ScriptedGemini([]), execute=SyntheticLoanRuntime(30),
                     budget=Budget(max_executions=0))
    assert store.get(1).status == 'failed' and store.get(1).evidence is None


def test_exhaustion_after_baseline_retains_honest_partial_evidence():
    store, _ = setup_run(candidate=candidate_source(30))
    result = run_pipeline(1, store=store, gemini=ScriptedGemini([]), execute=SyntheticLoanRuntime(30),
                          budget=Budget(max_executions=4))
    assert result.verification.matched == 2 and result.mutation.total == 0
    assert any('budget exhausted' in reason for reason in result.limitations)


def test_already_running_rejected_without_clearing_evidence():
    store, _ = setup_run()
    store.runs[1].status = 'running'
    with pytest.raises(PipelineConflict):
        run_pipeline(1, store=store, gemini=ScriptedGemini([]), execute=SyntheticLoanRuntime(30), budget=Budget())
    assert store.get(1).status == 'running'


def test_changed_candidate_never_receives_stale_results():
    store, _ = setup_run(candidate=candidate_source(30))
    runtime = SyntheticLoanRuntime(30)
    def edited(request, *, budget):
        response = runtime(request, budget=budget)
        store.runs[1].python_source = 'human changed this candidate'
        return response
    with pytest.raises(PipelineConflict):
        run_pipeline(1, store=store, gemini=ScriptedGemini([]), execute=edited, budget=Budget())
    assert store.get(1).python_source == 'human changed this candidate'
    assert store.get(1).evidence is None


def test_unbound_source_mapping_cleared_and_reported():
    store, _ = setup_run(candidate=candidate_source(30), mapped=False)
    result = run_pipeline(1, store=store, gemini=ScriptedGemini([]), execute=SyntheticLoanRuntime(30),
                          budget=Budget(max_mutants=1, max_executions=50))
    assert any('mapping cleared' in reason for reason in result.limitations)
    assert result.mutation.mutants[0].rule_ids == []


def test_review_summary_revalidates_raw_evidence_and_provenance():
    store, evidence, _ = run_complete()
    report = build_review_report(store.get(1))
    assert report['ready_for_human_review'] and report['execution_mode'] == 'mock'
    assert not report['real_execution'] and not report['behavioral_equivalence_proven']
    assert report['final_decision'] is None
    assert report['generated_tests']['accepted'] > 0
    forged = store.get(1)
    forged.evidence['verification']['cases'][0]['python']['stdout'] = 'forged mismatch'
    report = build_review_report(forged)
    assert not report['ready_for_human_review']
    assert any('raw execution' in issue for issue in report['issues'])


@pytest.mark.parametrize('field', ['python_source', 'cobol_source'])
def test_review_rejects_changed_sources(field):
    store, _, _ = run_complete()
    changed = store.get(1)
    setattr(changed, field, getattr(changed, field) + '\n* changed')
    report = build_review_report(changed)
    assert not report['ready_for_human_review'] and report['issues']


def test_missing_evidence_has_no_fabricated_mode():
    store, _ = setup_run()
    report = build_review_report(store.get(1))
    assert not report['ready_for_human_review'] and report['execution_mode'] is None

def test_provider_failure_is_sanitized_and_failed_without_fake_evidence():
    from app.pipeline.orchestration import PipelineFailure
    store, _ = setup_run()
    class BrokenGateway:
        def generate(self, *args, **kwargs):
            raise RuntimeError('SYNTHETIC_SECRET_SENTINEL')
    with pytest.raises(PipelineFailure) as caught:
        run_pipeline(1, store=store, gemini=BrokenGateway(), execute=SyntheticLoanRuntime(30), budget=Budget())
    assert 'SYNTHETIC_SECRET_SENTINEL' not in str(caught.value)
    assert store.get(1).status == 'failed' and store.get(1).evidence is None
    assert 'SYNTHETIC_SECRET_SENTINEL' not in store.get(1).progress.message


def test_review_detects_changed_inputs_even_when_ids_unchanged():
    store, _, _ = run_complete()
    changed = store.get(1)
    changed.test_cases[0].stdin = 'L001|999.00|5.00|10\nEND\n'
    report = build_review_report(changed)
    assert not report['ready_for_human_review']
    assert any('fingerprint' in issue for issue in report['issues'])


def test_review_detects_missing_case_binding_for_legacy_evidence():
    store, _, _ = run_complete()
    changed = store.get(1)
    changed.evidence['limitations'] = [x for x in changed.evidence['limitations'] if not x.startswith('Input-suite SHA256: ')]
    report = build_review_report(changed)
    assert not report['ready_for_human_review']
    assert any('fingerprint' in issue for issue in report['issues'])


def _fail_with(error):
    from app.pipeline.orchestration import PipelineFailure
    store, _ = setup_run()
    class Gateway:
        def generate(self, *args, **kwargs):
            raise error
    with pytest.raises(PipelineFailure) as caught:
        run_pipeline(1, store=store, gemini=Gateway(), execute=SyntheticLoanRuntime(30), budget=Budget())
    return store.get(1), str(caught.value)


@pytest.mark.parametrize('code', ['configuration', 'dependency', 'input_budget', 'quota', 'transient', 'api_failure',
                                  'token_overrun', 'invalid_response', 'candidate_syntax', 'candidate_protocol',
                                  'candidate_dependency', 'source_mapping'])
def test_known_intelligence_code_is_kept_in_progress_and_failure(code):
    from app.pipeline.intelligence import IntelligenceError
    run, failure = _fail_with(IntelligenceError(code, 'SYNTHETIC_SECRET_SENTINEL'))
    expected = f'Pipeline stopped (IntelligenceError: {code}).'
    assert run.status == 'failed' and run.evidence is None and run.verification is None
    assert run.progress.message == expected and failure == expected
    assert 'SYNTHETIC_SECRET_SENTINEL' not in run.progress.message + failure


@pytest.mark.parametrize('code', ['SYNTHETIC_SECRET_SENTINEL sk-abc', 'x' * 500, '', None, 7, 'Quota'])
def test_unknown_or_unsafe_intelligence_code_falls_back_generically(code):
    from app.pipeline.intelligence import IntelligenceError
    error = IntelligenceError('quota', 'SYNTHETIC_SECRET_SENTINEL')
    error.code = code
    run, failure = _fail_with(error)
    assert run.status == 'failed'
    assert run.progress.message == failure == 'Pipeline stopped (IntelligenceError: unrecognized).'
    assert 'SYNTHETIC_SECRET_SENTINEL' not in run.progress.message


def test_non_intelligence_exception_keeps_class_name_only():
    class Odd(Exception):
        code = 'quota'
    run, failure = _fail_with(Odd('SYNTHETIC_SECRET_SENTINEL'))
    assert run.status == 'failed' and run.progress.message == failure == 'Pipeline stopped (Odd).'
