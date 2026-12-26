"""Deterministic proposal regressions. Synthetic runtime never executes source code."""
from decimal import Decimal

import pytest

from app.pipeline.adapters import parse_record
from app.pipeline.contracts import Budget, MutationArtifacts, ProtocolSpec, RuleContract, source_sha256
from app.pipeline.gaps import _boundary, _deterministic, strengthen
from app.pipeline.testing import ScriptedGemini
from app.reports import ComparisonPolicy, Mutant, MutationReport
from app.schemas import TestCase
from test_gaps import Runtime
from test_core_integration import SyntheticLoanRuntime, candidate_source


def source(variable, threshold, padding=0):
    return '\n' * padding + f'''import sys
from decimal import Decimal
def parse_number(text):
    return Decimal(text.strip())
line = sys.stdin.readline()
parts = line.rstrip('\\n').split('|')
{variable} = parse_number(parts[3])
fee = 500 if {variable} > {threshold} else 0
'''


@pytest.mark.parametrize('variable,threshold,padding', [('days_dec', 30, 0), ('aging_amount', 45, 4),
                                                     ('delinquency', 100, 9)])
def test_provenance_derives_shifted_renamed_numeric_boundary(variable, threshold, padding):
    candidate = source(variable, threshold, padding)
    mutant = candidate.replace(' > ', ' >= ')
    line = next(n for n, text in enumerate(candidate.splitlines(), 1) if 'fee =' in text)
    rules = [RuleContract(id='R', description='synthetic overdue fee', cobol_lines=(1,),
                          python_lines=(line,), condition='overdue days exceed threshold', expected_behavior='fee')]
    assert _boundary(candidate, mutant, line, rules) == ('days', Decimal(threshold))


@pytest.mark.parametrize('threshold', [30, 45])
def test_distinguishing_threshold_reached_before_seed_contexts_exhaust_budget(threshold):
    candidate = source('arbitrary_age', threshold)
    mutant = candidate.replace(' > ', ' >= ')
    line = next(n for n, text in enumerate(candidate.splitlines(), 1) if 'fee =' in text)
    metadata = Mutant(id='M', operator='comparison_boundary', rule_ids=['R'], line=line,
                      description='synthetic comparison', source_sha256=source_sha256(mutant), status='survived')
    artifacts = MutationArtifacts(report=MutationReport(execution_mode='mock', candidate_sha256=source_sha256(candidate),
        total=1, killed=0, survived=1, timeout=0, invalid=0, score=0, mutants=[metadata]), sources={'M': mutant})
    cases = [TestCase(id=f'T{i}', stdin=f'L{i}|100.00|5.00|10\nEND\n', origin='initial') for i in range(10)]
    rules = [RuleContract(id='R', description='synthetic overdue fee', cobol_lines=(1,), python_lines=(line,),
                          condition='overdue days exceed threshold', expected_behavior='fee')]
    budget = Budget(max_api_calls=0, max_proposals=1, max_executions=100)
    result = strengthen('synthetic COBOL\n', candidate, artifacts, cases, rules, ProtocolSpec(),
                        gemini=ScriptedGemini([]), execute=Runtime(threshold), policy=ComparisonPolicy(), budget=budget)
    accepted = [g for g in result.generated_tests if g.accepted]
    assert len(accepted) == 1 and accepted[0].kills_target
    assert accepted[0].case.stdin == f'L0|100.00|5.00|{threshold}\nEND\n'
    assert budget.used['api_calls'] == 0 and budget.used['proposals'] == 1
    assert len(result.cases) == 11
    witness = result.witnesses[0]
    assert witness.cobol.stdout == witness.candidate.stdout
    assert witness.candidate.stdout != witness.mutants['M'].stdout
    assert all(r.status == 'ok' for r in (witness.cobol, witness.candidate, witness.mutants['M']))


@pytest.mark.parametrize('field,threshold', [('balance', Decimal('12.34')), ('rate', Decimal('5.25'))])
def test_financial_neighbors_use_one_cent_precision(field, threshold):
    seed = parse_record('L1|100.00|5.00|10')
    records = [parse_record(text) for text in _deterministic([seed], field, threshold, ProtocolSpec())]
    assert [getattr(r, field) for r in records] == [threshold, threshold - Decimal('0.01'), threshold + Decimal('0.01')]


def test_fractional_day_threshold_generates_only_representable_integer_neighbors():
    seed = parse_record('L1|100.00|5.00|10')
    records = [parse_record(text) for text in _deterministic([seed], 'days', Decimal('30.5'), ProtocolSpec())]
    assert [r.days for r in records] == [30, 31, 29, 32]


def test_threshold_shift_prioritizes_actual_predicate_difference():
    candidate = source('days_dec', 30)
    mutant = candidate.replace('> 30', '> 31')
    seed = parse_record('L1|100.00|5.00|10')
    records = [parse_record(text) for text in _deterministic([seed], 'days', Decimal(30), ProtocolSpec(),
                                                            candidate=candidate, mutant=mutant)]
    assert records[0].days == 31


def test_provenance_overrides_misleading_compatibility_alias():
    candidate = source('days', 30).replace('parts[3]', 'parts[1]')
    mutant = candidate.replace(' > ', ' >= ')
    line = next(n for n, text in enumerate(candidate.splitlines(), 1) if 'fee =' in text)
    rule = RuleContract(id='R', description='synthetic balance threshold', cobol_lines=(1,), python_lines=(line,),
                        condition='balance exceeds threshold', expected_behavior='fee')
    assert _boundary(candidate, mutant, line, [rule]) == ('balance', Decimal(30))


def test_seed_variation_stops_after_witness_so_budget_reaches_next_target():
    candidate = candidate_source(30)
    sources = {'M-inclusive': candidate.replace('> 30', '>= 30'),
               'M-shift': candidate.replace('> 30', '> 31')}
    mutants = [Mutant(id=identifier, operator='synthetic_boundary', rule_ids=['R'], line=4,
                      description='synthetic comparison', source_sha256=source_sha256(text), status='survived')
               for identifier, text in sources.items()]
    artifacts = MutationArtifacts(report=MutationReport(execution_mode='mock', candidate_sha256=source_sha256(candidate),
        total=2, killed=0, survived=2, timeout=0, invalid=0, score=0, mutants=mutants), sources=sources)
    cases = [TestCase(id=f'T{i}', stdin=f'L{i}|100.00|5.00|10\nEND\n', origin='initial') for i in range(10)]
    rule = RuleContract(id='R', description='synthetic overdue fee', cobol_lines=(1,), python_lines=(4,),
                        condition='days exceed threshold', expected_behavior='fee')
    budget = Budget(max_api_calls=0, max_proposals=6, max_executions=100)
    result = strengthen('synthetic COBOL\n', candidate, artifacts, cases, [rule], ProtocolSpec(),
                        gemini=ScriptedGemini([]), execute=SyntheticLoanRuntime(30), policy=ComparisonPolicy(), budget=budget)
    accepted = [g for g in result.generated_tests if g.accepted]
    assert {parse_record(g.case.stdin.splitlines()[0]).days for g in accepted} == {30, 31}
    assert {target for g in accepted for target in g.target_mutant_ids} == {'M-inclusive', 'M-shift'}
    assert budget.used['proposals'] <= 6 and budget.used['api_calls'] == 0


def test_generated_case_may_be_distinguished_by_raw_bytes_alone():
    candidate = source('arbitrary_age', 30)
    mutant = candidate.replace(' > ', ' >= ')
    line = next(n for n, text in enumerate(candidate.splitlines(), 1) if 'fee =' in text)
    metadata = Mutant(id='M', operator='comparison_boundary', rule_ids=['R'], line=line,
                      description='synthetic comparison', source_sha256=source_sha256(mutant), status='survived')
    artifacts = MutationArtifacts(report=MutationReport(execution_mode='mock', candidate_sha256=source_sha256(candidate),
        total=1, killed=0, survived=1, timeout=0, invalid=0, score=0, mutants=[metadata]), sources={'M': mutant})
    cases = [TestCase(id='T', stdin='L0|100.00|5.00|10\nEND\n', origin='initial')]
    rules = [RuleContract(id='R', description='synthetic overdue fee', cobol_lines=(1,), python_lines=(line,),
                          condition='overdue days exceed threshold', expected_behavior='fee')]
    runtime = Runtime(30)

    def execute(request, *, budget):
        """The mutant prints the candidate's text exactly; only the recorded bytes differ."""
        altered = request.source == mutant
        response = runtime(request.model_copy(update={'source': candidate}) if altered else request, budget=budget)
        response = response.model_copy(deep=True)
        for result in response.results:
            result.undecoded_sha256 = {'stdout': '0' * 64} if altered else {}
        return response

    result = strengthen('synthetic COBOL\n', candidate, artifacts, cases, rules, ProtocolSpec(),
                        gemini=ScriptedGemini([]), execute=execute, policy=ComparisonPolicy(),
                        budget=Budget(max_api_calls=0, max_proposals=1, max_executions=100))
    assert [g.accepted for g in result.generated_tests] == [True]
