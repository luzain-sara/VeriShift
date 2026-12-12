"""Synthetic mock-runtime tests; no candidate or mutant is executed on the host."""
import ast

import pytest

from app.reports import ComparisonPolicy, MutationReport
from app.schemas import ExecuteResponse, ExecResult, TestCase
from app.pipeline.contracts import Budget, RuleContract, source_sha256
from app.pipeline.mutation import generate_mutants, mutate
from app.pipeline.verification import verify


SOURCE = 'def penalty(days):\n    return 500 if days > 30 else 0\n'
POLICY = ComparisonPolicy()


def rules():
    return [RuleContract(id='R4', description='late penalty', cobol_lines=(1,), python_lines=(2,),
                         condition='positive balance and late days', expected_behavior='penalty')]


def cases(*days):
    return [TestCase(id=f'T{day}', stdin=f'L1|100.00|5.00|{day}\nEND\n', origin='initial') for day in days]


class SyntheticRuntime:
    """Handwritten fixture behavior, extracting threshold syntax without executing source."""
    def __init__(self, threshold=30, failure=None):
        self.threshold = threshold
        self.failure = failure
        self.requests = []

    def __call__(self, request, *, budget):
        budget.reserve(executions=len(request.test_cases))
        self.requests.append(request)
        threshold, inclusive = self.threshold, False
        if request.language == 'python':
            node = next(n for n in ast.walk(ast.parse(request.source)) if isinstance(n, ast.Compare))
            assert len(node.ops) == 1 and isinstance(node.comparators[0], ast.Constant)
            threshold = node.comparators[0].value
            inclusive = isinstance(node.ops[0], ast.GtE)
        results = []
        for case in request.test_cases:
            day = int(case.stdin.splitlines()[0].split('|')[3])
            output = '500' if (day >= threshold if inclusive else day > threshold) else '0'
            status, code, truncated = 'ok', 0, False
            if self.failure and request.language == 'python' and request.source != SOURCE:
                status = self.failure
                code = 124 if status == 'timeout' else 1
                if self.failure == 'truncated':
                    status, code, truncated = 'ok', 0, True
            results.append(ExecResult(test_case_id=case.id, status=status, exit_code=code, stdout=output,
                                      truncated=truncated, execution_mode='mock'))
        return ExecuteResponse(language=request.language, results=results)


def baseline(suite, runtime=None, source=SOURCE):
    runtime = runtime or SyntheticRuntime()
    return verify('synthetic reference', source, suite, execute=runtime, policy=POLICY, budget=Budget())


@pytest.mark.parametrize('boundary, expected', [(False, 'survived'), (True, 'killed')])
def test_missing_boundary_survives_and_added_boundary_kills(boundary, expected):
    suite = cases(10, 40, *([30] if boundary else []))
    runtime = SyntheticRuntime()
    result = mutate(SOURCE, rules(), suite, baseline=baseline(suite), execute=runtime,
                    policy=POLICY, budget=Budget(max_mutants=1))
    assert result.report.total == 1
    mutant = result.report.mutants[0]
    assert mutant.status == expected and mutant.rule_ids == ['R4']
    assert result.sources[mutant.id] == SOURCE.replace(' > ', ' >= ')
    assert mutant.killed_by == (['T30'] if boundary else [])
    assert result.report.execution_mode == 'mock'
    assert len(runtime.requests) == 1  # original candidate results reused
    assert result.report.candidate_sha256 == source_sha256(SOURCE)
    MutationReport.model_validate_json(result.report.model_dump_json())


@pytest.mark.parametrize('threshold', [30, 45])
def test_alternate_thresholds_have_stable_independent_edits(threshold):
    source = SOURCE.replace('30', str(threshold))
    plans = generate_mutants(source, rules(), budget=Budget())
    assert len(plans) == 3
    assert {p.operator for p in plans} == {'comparison_boundary', 'threshold_plus_one', 'threshold_minus_one'}
    assert len({p.source for p in plans}) == 3
    assert any(f'> {threshold - 1}' in p.source for p in plans)
    assert any(f'> {threshold + 1}' in p.source for p in plans)
    assert all(p.line == 2 and p.rule_ids == ('R4',) for p in plans)
    again = generate_mutants(source, rules(), budget=Budget())
    assert [p.id for p in again] == [p.id for p in plans]
    assert source == SOURCE.replace('30', str(threshold))
    # Each plan starts from unchanged source, never from another mutant.
    assert all(not ('>=' in p.source and f'>= {threshold + 1}' in p.source) for p in plans)


def test_comparison_operators_chains_and_unicode_locations():
    source = '# café\nx = 1 < days < 30\ny = days == 10\n'
    plans = generate_mutants(source, [], budget=Budget())
    boundary = [plan for plan in plans if plan.operator == 'comparison_boundary']
    assert len(boundary) == 3
    assert any('1 <= days < 30' in plan.source for plan in boundary)
    assert any('1 < days <= 30' in plan.source for plan in boundary)
    assert any('days != 10' in plan.source for plan in boundary)
    assert all('# café\n' in plan.source for plan in plans)


def test_decimal_threshold_and_selected_business_constant():
    source = 'from decimal import Decimal\npenalty = Decimal("500.00")\nlate = amount > Decimal("30.00")\n'
    rule = RuleContract(id='R', description='finance', cobol_lines=(1,), python_lines=(2, 3),
                        condition='threshold', expected_behavior='money')
    plans = generate_mutants(source, [rule], budget=Budget())
    assert any(plan.operator == 'numeric_constant' and "Decimal('501.00')" in plan.source for plan in plans)
    assert any("Decimal('29.00')" in plan.source for plan in plans)
    assert any('amount >= Decimal("30.00")' in plan.source for plan in plans)
    assert all(plan.rule_ids == ('R',) for plan in plans)


@pytest.mark.parametrize('status, expected', [('runtime_error', 'invalid'), ('compile_error', 'invalid'),
                                              ('timeout', 'timeout')])
def test_failed_mutants_never_survive(status, expected):
    suite = cases(10)
    result = mutate(SOURCE, rules(), suite, baseline=baseline(suite), execute=SyntheticRuntime(failure=status),
                    policy=POLICY, budget=Budget(max_mutants=1))
    assert result.report.mutants[0].status == expected
    assert result.report.survived == 0 and not result.report.mutants[0].killed_by
    assert result.report.score == (None if expected == 'invalid' else 0)


@pytest.mark.parametrize('failure', ['infra_error', 'truncated'])
def test_incomplete_execution_excluded_with_explicit_reason(failure):
    suite = cases(10)
    result = mutate(SOURCE, [], suite, baseline=baseline(suite), execute=SyntheticRuntime(failure=failure),
                    policy=POLICY, budget=Budget(max_mutants=1))
    assert result.report.total == 0 and result.report.score is None and not result.sources
    assert any('not scored' in reason for reason in result.unresolved)
    assert any('association unavailable' in reason for reason in result.unresolved)


def test_execution_and_generation_budgets_are_shared_and_bounded():
    suite = cases(10, 40)
    budget = Budget(max_mutants=1, max_executions=2)
    runtime = SyntheticRuntime()
    result = mutate(SOURCE, rules(), suite, baseline=baseline(suite), execute=runtime, policy=POLICY, budget=budget)
    assert budget.used['mutants'] == 1 and budget.used['executions'] == 2
    assert result.report.total == 1 and len(runtime.requests) == 1
    exhausted = mutate(SOURCE, rules(), suite, baseline=baseline(suite), execute=SyntheticRuntime(),
                       policy=POLICY, budget=Budget(max_executions=0))
    assert exhausted.report.total == 0
    assert any('budget exhausted' in reason for reason in exhausted.unresolved)
    assert generate_mutants(SOURCE, rules(), budget=Budget(max_mutants=0)) == []


def test_unsuccessful_or_stale_baseline_rejected_without_execution():
    suite = cases(10)
    evidence = baseline(suite)
    runtime = SyntheticRuntime()
    with pytest.raises(ValueError, match='hash'):
        mutate(SOURCE + '# edit\n', rules(), suite, baseline=evidence, execute=runtime, policy=POLICY, budget=Budget())
    with pytest.raises(ValueError, match='IDs'):
        mutate(SOURCE, rules(), cases(20), baseline=evidence, execute=runtime, policy=POLICY, budget=Budget())
    evidence.cases[0].python.stdout = 'wrong'
    with pytest.raises(ValueError, match='does not match'):
        mutate(SOURCE, rules(), suite, baseline=evidence, execute=runtime, policy=POLICY, budget=Budget())
    assert not runtime.requests


def test_mixed_provenance_is_rejected():
    suite = cases(10)
    runtime = SyntheticRuntime()
    def mixed(request, *, budget):
        response = runtime(request, budget=budget)
        for result in response.results:
            result.execution_mode = 'docker'
        return response
    with pytest.raises(ValueError, match='provenance'):
        mutate(SOURCE, rules(), suite, baseline=baseline(suite), execute=mixed,
               policy=POLICY, budget=Budget(max_mutants=1))


def test_no_operators_and_invalid_syntax():
    assert generate_mutants('print("hello")\n', [], budget=Budget()) == []
    with pytest.raises(SyntaxError):
        generate_mutants('if :', [], budget=Budget())


@pytest.mark.parametrize('literal', ['1e999999999', '-1e999999999'])
def test_extreme_decimal_exponent_is_not_a_numeric_mutation_site(literal):
    source = f'from decimal import Decimal\nlate = days > Decimal("{literal}")\n'
    plans = generate_mutants(source, [], budget=Budget())
    # Operator edits remain valid, but huge numeric values are never incremented/formatted.
    assert len(plans) == 1 and plans[0].operator == 'comparison_boundary'
    assert literal in plans[0].source
