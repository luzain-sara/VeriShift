"""Synthetic execution evidence only; these tests never run COBOL or candidates."""
from copy import deepcopy

import pytest

from app.reports import ComparisonPolicy, VerificationReport, validate_versioned
from app.schemas import CompileResult, ExecuteRequest, ExecuteResponse, ExecResult, TestCase
from app.pipeline.contracts import Budget, BudgetExceeded, source_sha256
from app.pipeline.testing import ScriptedExecutor
from app.pipeline.verification import compare, execute_checked, report_from_results, verify


def result(tid='T', **changes):
    return ExecResult(test_case_id=tid, status='ok', exit_code=0, stdout='same\n',
                      execution_mode='mock', **changes)


def changed(**changes):
    return ExecResult.model_validate(result().model_dump() | changes)


def comparison(left=None, right=None, policy=None):
    return compare(left or result(), right or result(), origin='initial',
                   policy=policy or ComparisonPolicy())


class SyntheticExecutor:
    def __init__(self, responses=None, *, reserve=True, after=None):
        self.responses = deepcopy(responses or {})
        self.requests = []
        self.reserve = reserve
        self.after = after

    def __call__(self, request, *, budget):
        if self.reserve:
            budget.reserve(executions=len(request.test_cases))
        self.requests.append(request.model_copy(deep=True))
        if self.after:
            self.after()
        response = self.responses.get(request.language.value)
        if response is not None:
            return response
        return ExecuteResponse(language=request.language,
                               results=[result(case.id) for case in request.test_cases])


def test_matching_raw_results_and_frontend_report_roundtrip():
    execute = SyntheticExecutor()
    source, candidate = 'COBOL\r\n', 'Python\n'
    cases = [TestCase(id='T', stdin='same\n', origin='initial')]
    budget = Budget()
    report = verify(source, candidate, cases, execute=execute, policy=ComparisonPolicy(), budget=budget)
    assert report.matched == report.total == 1 and report.mismatched == report.errored == 0
    assert report.execution_mode == 'mock' and budget.used['executions'] == 2
    assert report.cobol_sha256 == source_sha256(source)
    assert report.candidate_sha256 == source_sha256(candidate)
    assert report.cobol_sha256 != source_sha256(source.replace('\r\n', '\n'))
    assert execute.requests[0].test_cases == execute.requests[1].test_cases == cases
    assert execute.requests[0].source == source and execute.requests[1].source == candidate
    assert execute.requests[0].timeout_seconds == 10
    assert VerificationReport.model_validate_json(report.model_dump_json()) == report
    assert validate_versioned('verification', report.model_dump(mode='json'))['matched'] == 1


@pytest.mark.parametrize('changes,channel', [
    ({'stdout': 'different\n'}, 'stdout'),
    ({'stderr': 'warning'}, 'stderr'),
    ({'exit_code': None}, 'exit_code'),
    ({'stdout': 'same'}, 'stdout'),
    ({'stdout': 'same \n'}, 'stdout'),
    ({'stdout': 'same\r\n'}, 'stdout'),
    ({'output_files': {'OUT': ''}}, 'file:OUT'),
])
def test_exact_meaningful_differences(changes, channel):
    report = comparison(right=changed(**changes))
    assert report.verdict == 'mismatch'
    assert channel in [diff.channel for diff in report.diffs]
    assert report.normalizations_applied == []


def test_output_file_content_missing_empty_and_order():
    left = changed(output_files={'B': 'line1\nline2\n', 'A': ''})
    right = changed(output_files={'B': 'line1\nchanged\n'})
    compared = comparison(left, right)
    assert [(diff.channel, diff.line) for diff in compared.diffs] == [('file:A', None), ('file:B', 2)]
    assert compared.diffs[0].expected == '' and compared.diffs[0].actual == '<missing>'
    assert left.output_files['B'] == 'line1\nline2\n'


def test_normalizations_need_explicit_nonexact_policy_and_preserve_raw():
    left = changed(stdout='same \r\n', stderr='warning  ', output_files={'F': 'money  \r\n'})
    right = changed(stdout='same\n', stderr='warning', output_files={'F': 'money\n'})
    allowed = ['strip_trailing_spaces', 'crlf_to_lf']
    assert comparison(left, right, ComparisonPolicy(allowed_normalizations=allowed)).verdict == 'mismatch'
    compared = comparison(left, right, ComparisonPolicy(exact=False, allowed_normalizations=allowed))
    assert compared.verdict == 'match'
    assert compared.normalizations_applied == ['crlf_to_lf', 'strip_trailing_spaces']
    assert compared.cobol.stdout == 'same \r\n'
    assert compared.python.output_files == {'F': 'money\n'}
    assert comparison(right=changed(stdout='same\t\n'),
                      policy=ComparisonPolicy(exact=False, allowed_normalizations=['strip_trailing_spaces'])).verdict == 'mismatch'


@pytest.mark.parametrize('side,status,verdict', [
    ('cobol', 'runtime_error', 'cobol_error'), ('python', 'runtime_error', 'python_error'),
    ('cobol', 'compile_error', 'cobol_error'), ('python', 'compile_error', 'python_error'),
    ('cobol', 'timeout', 'cobol_error'), ('python', 'timeout', 'python_error'),
    ('cobol', 'infra_error', 'infra_error'), ('python', 'infra_error', 'infra_error'),
])
def test_execution_failures_never_match(side, status, verdict):
    failed = changed(status=status, exit_code=1)
    pair = {'left': result(), 'right': result()}
    pair['left' if side == 'cobol' else 'right'] = failed
    assert comparison(**pair).verdict == verdict
    assert comparison(failed, failed).verdict != 'match'


@pytest.mark.parametrize('side', ['cobol', 'python'])
def test_truncated_evidence_never_matches(side):
    pair = {'left': result(), 'right': result()}
    pair['left' if side == 'cobol' else 'right'] = changed(truncated=True)
    assert comparison(**pair).verdict == 'truncated'


@pytest.mark.parametrize('changes', [{'test_case_id': 'other'}, {'execution_mode': 'docker'},
                                    {'exit_code': 1}, {'duration_ms': -1}])
def test_inconsistent_pair_rejected(changes):
    with pytest.raises(ValueError):
        comparison(right=changed(**changes))


@pytest.mark.parametrize('cases', [[], [TestCase(id='')], [TestCase(id='T'), TestCase(id='T')]])
def test_invalid_case_ids_rejected_before_execution(cases):
    execute = SyntheticExecutor()
    with pytest.raises(ValueError):
        verify('c', 'p', cases, execute=execute, policy=ComparisonPolicy(), budget=Budget())
    assert execute.requests == []


@pytest.mark.parametrize('results', [[], [result('other')], [result(), result()],
                                   [result('B'), result('T')]])
def test_missing_extra_duplicate_out_of_order_execution_ids(results):
    response = ExecuteResponse(language='cobol', results=results)
    execute = SyntheticExecutor({'cobol': response})
    with pytest.raises(ValueError, match='IDs'):
        verify('c', 'p', [TestCase(id='T')], execute=execute, policy=ComparisonPolicy(), budget=Budget())


def test_mixed_provenance_within_response_and_between_languages_rejected():
    response = ExecuteResponse(language='cobol', results=[result('T'), changed(test_case_id='B', execution_mode='docker')])
    with pytest.raises(ValueError, match='provenance'):
        verify('c', 'p', [TestCase(id='T'), TestCase(id='B')],
               execute=SyntheticExecutor({'cobol': response}), policy=ComparisonPolicy(), budget=Budget())
    with pytest.raises(ValueError, match='provenance'):
        verify('c', 'p', [TestCase(id='T')],
               execute=SyntheticExecutor({'python': ExecuteResponse(language='python', results=[changed(execution_mode='docker')])}),
               policy=ComparisonPolicy(), budget=Budget())


def test_report_counts_execution_errors():
    cases = [TestCase(id='T'), TestCase(id='B'), TestCase(id='C')]
    left = [result(case.id) for case in cases]
    right = [result(), result('B').model_copy(update={'stdout': 'wrong'}),
             ExecResult.model_validate(result('C').model_dump() | {'status': 'timeout', 'exit_code': None})]
    report = report_from_results('c', 'p', cases, cobol_results=left, python_results=right, policy=ComparisonPolicy())
    assert (report.total, report.matched, report.mismatched, report.errored) == (3, 1, 1, 1)
    assert all(case.origin == 'manual' for case in report.cases)
    assert report.cases[2].python.status == 'timeout'


def test_reusing_explicit_results_never_dispatches_and_rejects_wrong_ids():
    kwargs = dict(cobol_results=[result()], python_results=[result()], policy=ComparisonPolicy())
    report = report_from_results('c', 'p', [TestCase(id='T')], **kwargs)
    assert report.matched == 1
    with pytest.raises(ValueError):
        report_from_results('c', 'p', [TestCase(id='different')], **kwargs)


def test_execution_budget_preflight_and_no_double_charge():
    execute = SyntheticExecutor()
    with pytest.raises(BudgetExceeded):
        verify('c', 'p', [TestCase(id='T')], execute=execute, policy=ComparisonPolicy(), budget=Budget(max_executions=1))
    assert execute.requests == []
    for reserves in [True, False]:
        budget = Budget(max_executions=2)
        verify('c', 'p', [TestCase(id='T')], execute=SyntheticExecutor(reserve=reserves), policy=ComparisonPolicy(), budget=budget)
        assert budget.used['executions'] == 2


def test_timeout_bounds_and_post_execution_walltime():
    clock = [0.0]
    budget = Budget(wall_seconds=2, clock=lambda: clock[0])
    execute = SyntheticExecutor(after=lambda: clock.__setitem__(0, 2))
    with pytest.raises(BudgetExceeded):
        verify('c', 'p', [TestCase(id='T')], execute=execute, policy=ComparisonPolicy(), budget=budget)
    assert execute.requests[0].timeout_seconds == 2 and len(execute.requests) == 1


def test_scripted_executor_is_supported_with_explicit_bounded_timeout():
    case = TestCase(id='T')
    steps = [(ExecuteRequest(language=language, source=source, test_cases=[case], timeout_seconds=10),
              ExecuteResponse(language=language, results=[result()])) for language, source in [('cobol', 'c'), ('python', 'p')]]
    budget = Budget()
    assert verify('c', 'p', [case], execute=ScriptedExecutor(steps), policy=ComparisonPolicy(), budget=budget).matched == 1
    assert budget.used['executions'] == 2


def test_response_language_and_compile_metadata_are_validated():
    request = ExecuteRequest(language='cobol', source='c', test_cases=[TestCase(id='T')])
    with pytest.raises(ValueError, match='language'):
        execute_checked(request, execute=SyntheticExecutor({'cobol': ExecuteResponse(language='python', results=[result()])}), budget=Budget())
    response = ExecuteResponse(language='cobol', results=[result()], compile=CompileResult(status='ok'))
    with pytest.raises(ValueError, match='isolated'):
        execute_checked(request, execute=SyntheticExecutor({'cobol': response}), budget=Budget())
