"""Deterministic synthetic execution evidence; no generated program is executed."""
import ast
from decimal import Decimal
import operator

import pytest

from app.reports import ComparisonPolicy, Mutant, MutationReport
from app.schemas import ExecuteResponse, ExecResult, TestCase
from app.pipeline.contracts import Budget, MutationArtifacts, ProtocolSpec, RuleContract, source_sha256
from app.pipeline.gaps import strengthen
from app.pipeline.testing import ScriptedGemini
from app.pipeline.adapters import parse_record


def setup(threshold=30, variable='days'):
    candidate = f'def fee({variable}):\n    return 500 if {variable} > {threshold} else 0\n'
    mutant = candidate.replace(' > ', ' >= ')
    metadata = Mutant(id='M', operator='comparison_boundary', rule_ids=['R'], line=2,
                      description='synthetic comparison', source_sha256=source_sha256(mutant), status='survived')
    report = MutationReport(execution_mode='mock', candidate_sha256=source_sha256(candidate), total=1,
                            killed=0, survived=1, timeout=0, invalid=0, score=0, mutants=[metadata])
    artifacts = MutationArtifacts(report=report, sources={'M': mutant})
    cases = [TestCase(id=f'T{day}', stdin=f'L1|100.00|5.00|{day}\nEND\n', origin='initial') for day in [10, 60]]
    rule = RuleContract(id='R', description='synthetic rule', cobol_lines=(1,), python_lines=(2,),
                        condition=f'{variable} > {threshold}', expected_behavior='fee', variables=(variable,))
    return candidate, artifacts, cases, [rule]


class Runtime:
    def __init__(self, threshold=30, fail_reference=None, fail_mutant=None, candidate_threshold=None, invalid_output=False):
        self.threshold = threshold
        self.fail_reference, self.fail_mutant = fail_reference, fail_mutant
        self.candidate_threshold = candidate_threshold
        self.invalid_output = invalid_output
        self.calls = []

    def __call__(self, request, *, budget):
        budget.reserve(executions=len(request.test_cases))
        self.calls.append(request)
        mutated = request.language == 'python' and '>=' in request.source
        status = self.fail_reference if request.language == 'cobol' else self.fail_mutant if mutated else None
        status = status or 'ok'
        threshold = self.candidate_threshold if request.language == 'python' and self.candidate_threshold is not None else self.threshold
        output = []
        for case in request.test_cases:
            record = parse_record(case.stdin.splitlines()[0])
            fee = 500 if (operator.ge(record.days, threshold) if mutated else operator.gt(record.days, threshold)) else 0
            stdout = ('ENTER RECORD: ID|BALANCE|RATE|DAYS\n'
                      f'RESULT|{record.loan_id}|SUCCESS|5.00|{fee:.2f}|{105+fee:.2f}\n'
                      'ENTER RECORD: ID|BALANCE|RATE|DAYS\nBATCH_COMPLETE\nRECORDS_PROCESSED|0001\n')
            if self.invalid_output:
                stdout = 'malformed\n'
            output.append(ExecResult(test_case_id=case.id, status=status, exit_code=0 if status == 'ok' else 1,
                                     stdout=stdout, execution_mode='mock'))
        return ExecuteResponse(language=request.language, results=output, mode=request.mode)


def run(runtime=None, gemini=None, budget=None, threshold=30, variable='days'):
    candidate, artifacts, cases, rules = setup(threshold, variable)
    runtime = runtime or Runtime(threshold)
    result = strengthen('synthetic COBOL\n', candidate, artifacts, cases, rules, ProtocolSpec(),
                        gemini=gemini or ScriptedGemini([]), execute=runtime,
                        policy=ComparisonPolicy(), budget=budget or Budget())
    return result, runtime


@pytest.mark.parametrize('threshold', [30, 45, 100])
def test_missing_boundary_is_derived_and_validated(threshold):
    result, runtime = run(threshold=threshold)
    accepted = [test for test in result.generated_tests if test.accepted]
    assert len(accepted) == 1
    assert parse_record(accepted[0].case.stdin.splitlines()[0]).days == threshold
    assert accepted[0].kills_target and accepted[0].target_mutant_ids == ['M']
    assert len(result.cases) == 3 and len(result.witnesses) == 3
    assert all(w.cobol.execution_mode == 'mock' for w in result.witnesses)
    assert any(len(request.test_cases) == 3 and request.language == 'python' for request in runtime.calls)
    assert not result.remaining_gaps


def test_proposals_are_semantically_deduplicated():
    result, _ = run(gemini=ScriptedGemini([]))
    assert len(result.generated_tests) == 3  # duplicate seed contexts collapse to t-1,t,t+1
    assert len({test.case.stdin for test in result.generated_tests}) == 3
    assert len({test.id for test in result.generated_tests}) == 3


@pytest.mark.parametrize('reference_status', ['runtime_error', 'timeout', 'infra_error'])
def test_failed_cobol_never_accepts(reference_status):
    result, _ = run(Runtime(fail_reference=reference_status))
    assert not any(test.accepted for test in result.generated_tests)
    assert all(test.cobol_status == reference_status for test in result.generated_tests)
    assert any('no execution-validated' in gap for gap in result.remaining_gaps)


@pytest.mark.parametrize('mutant_status', ['runtime_error', 'timeout', 'infra_error'])
def test_mutant_failure_does_not_kill(mutant_status):
    result, _ = run(Runtime(fail_mutant=mutant_status))
    assert not any(test.accepted or test.kills_target for test in result.generated_tests)
    assert all('crashes are not' in test.reason for test in result.generated_tests)


def test_actual_candidate_mismatch_is_a_separate_defect():
    result, _ = run(Runtime(candidate_threshold=28))
    assert not any(test.accepted for test in result.generated_tests)
    assert result.witnesses and any(w.cobol.stdout != w.candidate.stdout for w in result.witnesses)
    assert any(gap.startswith('candidate_defect:') for gap in result.remaining_gaps)
    assert any('candidate defect' in test.reason for test in result.generated_tests)


def test_invalid_protocol_output_is_not_accepted():
    result, _ = run(Runtime(invalid_output=True))
    assert result.witnesses and all(w.candidate.stdout == 'malformed\n' for w in result.witnesses)
    assert any('invalid evidence' in gap for gap in result.remaining_gaps)


def test_contextual_proposals_reject_invalid_duplicate_and_out_of_domain_inputs():
    gemini = ScriptedGemini([{'records': ['bad', 'L1|100.00|5.00|30', 'L1|100|5|30',
                                         'L1|100.00|5.00|10000'], 'rationale': 'synthetic'}])
    result, _ = run(gemini=gemini, variable='x')
    assert sum(test.accepted for test in result.generated_tests) == 1
    assert len(gemini.prompts) == 1
    assert any('rejected unsupported' in gap for gap in result.remaining_gaps)


def test_missing_rule_association_is_flagged_without_guessing():
    candidate, artifacts, cases, rules = setup()
    artifacts.report.mutants[0].rule_ids = []
    result = strengthen('source', candidate, artifacts, cases, rules, ProtocolSpec(),
                        gemini=ScriptedGemini([]), execute=Runtime(), policy=ComparisonPolicy(), budget=Budget())
    assert not result.generated_tests
    assert any('missing source-linked' in gap for gap in result.remaining_gaps)


@pytest.mark.parametrize('budget', [Budget(max_proposals=0), Budget(max_executions=0), Budget(max_executions=2)])
def test_budget_exhaustion_returns_explicit_partial_analysis(budget):
    result, _ = run(budget=budget)
    assert not any(test.accepted for test in result.generated_tests)
    assert any('budget' in gap.lower() or 'incomplete' in gap.lower() for gap in result.remaining_gaps)


def test_ambiguous_field_without_api_budget_is_unresolved():
    result, _ = run(variable='x', budget=Budget(max_api_calls=0))
    assert not result.generated_tests
    assert any('ambiguous' in gap for gap in result.remaining_gaps)


def test_modified_candidate_is_rejected_before_execution():
    candidate, artifacts, cases, rules = setup()
    runtime = Runtime()
    with pytest.raises(ValueError, match='different candidate'):
        strengthen('source', candidate + '\n', artifacts, cases, rules, ProtocolSpec(),
                   gemini=ScriptedGemini([]), execute=runtime, policy=ComparisonPolicy(), budget=Budget())
    assert runtime.calls == []


def test_extreme_decimal_exponent_is_rejected_without_context_overflow():
    from app.pipeline.gaps import _number
    node = ast.parse("Decimal('1e999999999')", mode='eval').body
    assert _number(node) is None


def test_the_search_leaves_room_to_reverify_what_it_adds():
    result, _ = run(budget=Budget(max_executions=8))
    assert not result.generated_tests  # nothing is tried that could not be verified afterwards
    assert any('budget exhausted' in gap for gap in result.remaining_gaps)
