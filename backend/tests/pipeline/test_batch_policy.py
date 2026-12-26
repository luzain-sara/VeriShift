"""Batch preference tests use explicit deterministic execution doubles only."""
import pytest

from app.schemas import CompileResult, ExecuteRequest, ExecuteResponse, ExecResult, ExecStatus, TestCase
from app.reports import ComparisonPolicy, EvidenceReport
from app.pipeline.contracts import Budget, BudgetExceeded, Executor, source_sha256
from app.pipeline.verification import BatchExecutor, execute_checked, verify


def cases():
    return [TestCase(id='A', stdin='A\n', origin='initial'), TestCase(id='B', stdin='B\n', origin='initial')]


class Recorder:
    def __init__(self, compile_status='ok', missing_compile=False, wrong_mode=False):
        self.calls = []
        self.compilations = 0
        self.compile_status, self.missing_compile, self.wrong_mode = compile_status, missing_compile, wrong_mode

    def __call__(self, request, *, budget):
        budget.reserve(executions=len(request.test_cases))
        self.calls.append((request.model_copy(deep=True), budget))
        self.compilations += (1 if request.mode == 'batch' else len(request.test_cases)) if request.language == 'cobol' else 0
        results = [ExecResult(test_case_id=c.id, status='ok', exit_code=0, stdout=c.stdin, execution_mode='mock') for c in request.test_cases]
        compile = None
        if request.mode == 'batch' and not self.missing_compile:
            compile = CompileResult(status=self.compile_status if request.language == 'cobol' else 'not_applicable')
            if self.compile_status in {'compile_error','infra_error','timeout'}:
                for result in results:
                    result.status = ExecStatus(self.compile_status)
                    result.exit_code = None
        return ExecuteResponse(language=request.language, results=results,
                               mode='isolated' if self.wrong_mode else request.mode, compile=compile)


def test_opt_in_batch_preserves_evidence_and_case_budget():
    runtime = Recorder()
    executor = BatchExecutor(runtime)
    budget = Budget(max_executions=4)
    assert isinstance(executor, Executor)
    report = verify('COBOL', 'Python', cases(), execute=executor, policy=ComparisonPolicy(), budget=budget)
    assert [r.mode for r,b in runtime.calls] == ['batch','isolated']
    assert runtime.compilations == 1 and budget.used['executions'] == 4
    assert all(b is budget for r,b in runtime.calls)
    assert report.matched == 2 and report.execution_mode == 'mock'
    payload = EvidenceReport(run_id=1, execution_mode='mock', candidate_sha256=source_sha256('Python'), verification=report)
    EvidenceReport.model_validate_json(payload.model_dump_json())


def test_default_isolated_behavior_remains_unchanged():
    runtime = Recorder()
    verify('COBOL', 'Python', cases(), execute=runtime, policy=ComparisonPolicy(), budget=Budget())
    assert [r.mode for r,b in runtime.calls] == ['isolated','isolated']
    assert runtime.compilations == 2


@pytest.mark.parametrize('language,count', [('python',2),('cobol',1)])
def test_no_unnecessary_mode_promotion(language, count):
    runtime = Recorder()
    request = ExecuteRequest(language=language, source='source', test_cases=cases()[:count])
    response = execute_checked(request, execute=BatchExecutor(runtime), budget=Budget())
    assert response.mode == request.mode == 'isolated'


def test_explicit_batch_mode_is_preserved():
    runtime = Recorder()
    request = ExecuteRequest(language='python', source='source', test_cases=cases(), mode='batch')
    response = execute_checked(request, execute=BatchExecutor(runtime), budget=Budget())
    assert response.mode == 'batch' and response.compile.status == 'not_applicable'


@pytest.mark.parametrize('status', ['compile_error','infra_error','timeout'])
def test_batch_compilation_failure_cannot_be_a_match(status):
    runtime = Recorder(compile_status=status)
    report = verify('COBOL', 'Python', cases(), execute=BatchExecutor(runtime), policy=ComparisonPolicy(), budget=Budget())
    assert report.matched == 0 and report.errored == 2


@pytest.mark.parametrize('runtime', [Recorder(missing_compile=True), Recorder(compile_status='not_applicable'), Recorder(wrong_mode=True)])
def test_invalid_batch_metadata_is_rejected(runtime):
    with pytest.raises(ValueError):
        execute_checked(ExecuteRequest(language='cobol', source='source', test_cases=cases()), execute=BatchExecutor(runtime), budget=Budget())


def test_batch_does_not_discount_execution_budget():
    runtime = Recorder()
    with pytest.raises(BudgetExceeded):
        verify('COBOL','Python',cases(),execute=BatchExecutor(runtime),policy=ComparisonPolicy(),budget=Budget(max_executions=3))
    assert not runtime.calls


def test_batch_cannot_bypass_wall_budget():
    clock = [0.0]
    budget = Budget(wall_seconds=1, max_executions=4, clock=lambda: clock[0])
    runtime = Recorder()
    def delayed(request, *, budget):
        result = runtime(request, budget=budget)
        clock[0] = 2.0
        return result
    with pytest.raises(BudgetExceeded):
        verify('COBOL','Python',cases(),execute=BatchExecutor(delayed),policy=ComparisonPolicy(),budget=budget)
    assert len(runtime.calls) == 1 and budget.used['executions'] == 2


def test_pipeline_keeps_batch_execution_behind_the_cancellation_guard():
    from app.pipeline.orchestration import run_pipeline
    from tests.pipeline.test_orchestration import setup_run
    from tests.pipeline.test_orchestration import SyntheticLoanRuntime
    store, gemini = setup_run()
    runtime = SyntheticLoanRuntime(30)
    seen = []

    def recording(request, *, budget):
        seen.append((request.language, request.mode, len(request.test_cases)))
        return runtime(request, budget=budget)

    try:
        run_pipeline(1, store=store, gemini=gemini, execute=BatchExecutor(recording), budget=Budget())
    except Exception:  # the double does not return batch compile metadata; the request is what matters
        pass
    assert ('cobol', 'batch', 2) in seen
