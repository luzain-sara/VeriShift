"""Final QA regressions; all executor behavior is synthetic and explicitly mock."""
from decimal import Decimal

import pytest

from app.reports import ComparisonPolicy
from app.schemas import ExecuteRequest, ExecuteResponse, ExecResult, TestCase
from app.pipeline.adapters import LoanRecord, serialize_records
from app.pipeline.contracts import Budget
from app.pipeline.verification import execute_checked, verify


def okay(identifier='T', stdout='same\n'):
    return ExecResult(test_case_id=identifier, status='ok', exit_code=0,
                      stdout=stdout, execution_mode='mock')


@pytest.mark.parametrize('change', ['source', 'stdin', 'files', 'output_files', 'identifier'])
def test_executor_cannot_change_source_or_input_snapshot_and_return_valid_evidence(change):
    case = TestCase(id='T', stdin='original\n', files={'IN.DAT': 'original'}, output_files=['OUT.DAT'])
    request = ExecuteRequest(language='python', source='original source', test_cases=[case])

    def mutating_executor(dispatched, *, budget):
        budget.reserve(executions=1)
        if change == 'source':
            dispatched.source = 'different source'
        elif change == 'stdin':
            dispatched.test_cases[0].stdin = 'different\n'
        elif change == 'files':
            dispatched.test_cases[0].files['IN.DAT'] = 'different'
        elif change == 'output_files':
            dispatched.test_cases[0].output_files.clear()
        else:
            dispatched.test_cases[0].id = 'different'
        return ExecuteResponse(language=dispatched.language,
            results=[okay(dispatched.test_cases[0].id)])

    with pytest.raises(ValueError, match='mutated'):
        execute_checked(request, execute=mutating_executor, budget=Budget())
    assert request.source == 'original source' and request.test_cases[0] == case


def test_requested_comparison_policy_is_snapshotted_before_execution():
    requested = ComparisonPolicy()

    def executor(request, *, budget):
        budget.reserve(executions=1)
        # A caller-shared policy changed during execution must not change this attempt.
        requested.exact = False
        requested.allowed_normalizations.append('strip_trailing_spaces')
        stdout = 'same \n' if request.language == 'cobol' else 'same\n'
        return ExecuteResponse(language=request.language, results=[okay(stdout=stdout)])

    report = verify('original cobol', 'actual candidate', [TestCase(id='T')],
                    execute=executor, policy=requested, budget=Budget())
    assert report.policy.exact and report.policy.allowed_normalizations == []
    assert report.mismatched == 1 and report.matched == report.errored == 0


@pytest.mark.parametrize('change', [
    {'days': -1}, {'days': Decimal('1.5')}, {'balance': Decimal('-0.01')},
    {'balance': Decimal('1.001')}, {'rate': 0.1}, {'loan_id': 'L1\nEND'},
])
def test_unvalidated_frozen_record_copy_cannot_escape_supported_domain(change):
    good = LoanRecord(loan_id='L1', balance='100.00', rate='5.00', days=10)
    copied = good.model_copy(update=change)  # Pydantic intentionally does not validate copy updates.
    with pytest.raises(ValueError):
        serialize_records([copied])


def test_valid_frozen_record_copy_keeps_exact_batch_serialization():
    good = LoanRecord(loan_id='L1', balance='100.00', rate='5.00', days=10)
    changed = good.model_copy(update={'days': 30})
    assert serialize_records([good, changed]) == 'L1|100.00|5.00|10\nL1|100.00|5.00|30\nEND\n'
