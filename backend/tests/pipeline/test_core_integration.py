"""MOCK runtime only: trusted synthetic loan fixtures, never COBOL execution.

The double recognizes a single fixture AST shape; it does not execute candidate code.
"""
import ast
from decimal import Decimal, ROUND_HALF_UP
import operator

import pytest

from app.schemas import ExecuteResponse, ExecResult, TestCase
from app.reports import ComparisonPolicy, EvidenceReport, MutationReport, validate_versioned
from app.pipeline.adapters import parse_record
from app.pipeline.contracts import Budget, MutationArtifacts, ProtocolSpec, RuleContract, source_sha256
from app.pipeline.verification import verify
from app.pipeline.mutation import mutate
from app.pipeline.gaps import strengthen
from app.pipeline.testing import ScriptedGemini


def quoted(rule, candidate):
    """A scripted rule as the model returns it: its Python lines quoted, not only numbered."""
    lines = candidate.splitlines()
    return rule | {'python_first': lines[rule['python_lines'][0] - 1], 'python_last': lines[rule['python_lines'][-1] - 1]}


def candidate_source(threshold):
    return f'''from decimal import Decimal, ROUND_HALF_UP
import sys
def penalty(days):
    return 500 if days > {threshold} else 0
count = 0
while True:
    print("ENTER RECORD: ID|BALANCE|RATE|DAYS")
    line = sys.stdin.readline().rstrip("\\n")
    if line == "END":
        break
    loan_id, balance, rate, days = line.split("|")
    balance, rate, days = Decimal(balance), Decimal(rate), int(days)
    interest = (balance * rate / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    fee = Decimal(penalty(days)) if balance > 0 else Decimal(0)
    total = balance + interest + fee
    print(f"RESULT|{{loan_id}}|SUCCESS|{{interest:.2f}}|{{fee:.2f}}|{{total:.2f}}")
    count += 1
print("BATCH_COMPLETE")
print(f"RECORDS_PROCESSED|{{count:04d}}")
'''


class SyntheticLoanRuntime:
    """Return explicit mock transcripts for our narrow synthetic fixture only."""
    def __init__(self, threshold):
        self.threshold = threshold
        self.requests = []

    def __call__(self, request, *, budget):
        budget.reserve(executions=len(request.test_cases))
        self.requests.append(request.model_copy(deep=True))
        if request.language == 'python':
            tree = ast.parse(request.source)
            functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'penalty']
            assert len(functions) == 1 and len(functions[0].body) == 1
            expression = functions[0].body[0].value
            assert isinstance(expression, ast.IfExp)
            assert isinstance(expression.test.left, ast.Name) and expression.test.left.id == 'days'
            assert len(expression.test.ops) == len(expression.test.comparators) == 1
            assert all(isinstance(n, ast.Constant) and type(n.value) is int
                       for n in [expression.body, expression.orelse, expression.test.comparators[0]])
            operation = {ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Lt: operator.lt,
                         ast.LtE: operator.le, ast.Eq: operator.eq, ast.NotEq: operator.ne}[type(expression.test.ops[0])]
            threshold = expression.test.comparators[0].value
            fee_on, fee_off = expression.body.value, expression.orelse.value
        else:
            operation, threshold, fee_on, fee_off = operator.gt, self.threshold, 500, 0
        results = []
        for case in request.test_cases:
            lines = case.stdin.splitlines()
            assert lines[-1] == 'END'
            transcript = []
            for line in lines[:-1]:
                record = parse_record(line)
                fee = Decimal(fee_on if operation(record.days, threshold) else fee_off) if record.balance > 0 else Decimal(0)
                interest = (record.balance * record.rate / 100).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
                transcript.extend(['ENTER RECORD: ID|BALANCE|RATE|DAYS',
                                   f'RESULT|{record.loan_id}|SUCCESS|{interest:.2f}|{fee:.2f}|{record.balance + interest + fee:.2f}'])
            transcript.extend(['ENTER RECORD: ID|BALANCE|RATE|DAYS', 'BATCH_COMPLETE',
                               f'RECORDS_PROCESSED|{len(lines)-1:04d}', ''])
            results.append(ExecResult(test_case_id=case.id, status='ok', exit_code=0,
                                      stdout='\n'.join(transcript), execution_mode='mock'))
        return ExecuteResponse(language=request.language, results=results, mode=request.mode)


def boundary_only(artifacts, threshold):
    selected = []
    for mutant in artifacts.report.mutants:
        tree = ast.parse(artifacts.sources[mutant.id])
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'penalty')
        comparison = function.body[0].value.test
        if isinstance(comparison.ops[0], ast.GtE) and comparison.comparators[0].value == threshold:
            selected.append(mutant)
    assert len(selected) == 1 and selected[0].status == 'survived'
    report = MutationReport(execution_mode='mock', candidate_sha256=artifacts.report.candidate_sha256,
                            total=1, killed=0, survived=1, timeout=0, invalid=0, score=0,
                            mutants=selected)
    return MutationArtifacts(report=report, sources={m.id: artifacts.sources[m.id] for m in selected})


@pytest.mark.parametrize('threshold', [30, 45])
def test_complete_mutation_guided_loop_is_mock_evidence(threshold):
    candidate = candidate_source(threshold)
    original = candidate
    cobol = f'      * SYNTHETIC MOCK REFERENCE: DAYS > {threshold}\n'
    rule = RuleContract(id='R-PENALTY', description='Synthetic overdue fee', cobol_lines=(1,),
                        python_lines=(4,), condition=f'days > {threshold}', expected_behavior='500 fee',
                        variables=('days',), boundaries=(f'days = {threshold}',))
    cases = [TestCase(id=f'I{day}', stdin=f'L001|100.00|5.00|{day}\nEND\n',
                      origin='initial', rule_ids=[rule.id]) for day in (10, 60)]
    budget = Budget(max_executions=250, max_mutants=30, max_proposals=12)
    runtime = SyntheticLoanRuntime(threshold)
    policy = ComparisonPolicy()
    baseline = verify(cobol, candidate, cases, execute=runtime, policy=policy, budget=budget)
    assert baseline.matched == 2 and baseline.execution_mode == 'mock'
    artifacts = mutate(candidate, [rule], cases, baseline=baseline, execute=runtime, policy=policy, budget=budget)
    target = boundary_only(artifacts, threshold)
    target_id = target.report.mutants[0].id
    gap = strengthen(cobol, candidate, target, cases, [rule], ProtocolSpec(),
                     gemini=ScriptedGemini([]), execute=runtime, policy=policy, budget=budget)
    accepted = [g for g in gap.generated_tests if g.accepted]
    assert accepted and any(parse_record(g.case.stdin.splitlines()[0]).days == threshold for g in accepted)
    assert all(g.kills_target and target_id in g.target_mutant_ids for g in accepted)
    assert len(gap.cases) > len(cases) and all(w.cobol.execution_mode == 'mock' for w in gap.witnesses)
    final = verify(cobol, candidate, list(gap.cases), execute=runtime, policy=policy, budget=budget)
    assert final.matched == len(gap.cases) and final.mismatched == final.errored == 0
    challenged = mutate(candidate, [rule], list(gap.cases), baseline=final,
                        execute=runtime, policy=policy, budget=budget)
    updated_target = next(m for m in challenged.report.mutants if m.id == target_id)
    assert updated_target.status == 'killed'
    assert set(updated_target.killed_by) & {g.id for g in accepted}
    evidence = EvidenceReport(run_id=1, execution_mode='mock', candidate_sha256=source_sha256(candidate),
                              verification=final, mutation=challenged.report,
                              generated_tests=list(gap.generated_tests),
                              limitations=['Synthetic mock-runtime integration; no COBOL or generated program executed.',
                                           *gap.remaining_gaps])
    assert validate_versioned('evidence', evidence.model_dump(mode='json'))['final_decision'] is None
    assert candidate == original
    # The strengthened suite is actually dispatched against the unchanged candidate.
    assert any(r.language == 'python' and r.source == original
               and [c.id for c in r.test_cases] == [c.id for c in gap.cases] for r in runtime.requests)
