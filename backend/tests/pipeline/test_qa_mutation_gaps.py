"""Final QA regressions: trusted AST inspection only; no generated code execution."""
import ast
from decimal import Decimal

import pytest

from app.pipeline.adapters import parse_record
from app.pipeline.contracts import Budget, ProtocolSpec, RuleContract
from app.pipeline.gaps import _boundary, _deterministic, strengthen
from app.pipeline.mutation import _split_parts, generate_mutants
from app.pipeline.testing import ScriptedGemini
from app.reports import ComparisonPolicy


@pytest.mark.parametrize('transform', ['days *= 2', 'days = adjust(days)', 'days = parts[1]'])
def test_ambiguous_or_transformed_protocol_alias_does_not_restore_field_inference(transform):
    candidate = ("line = input()\nparts = line.split('|')\n"
                 "days = int(parts[3])\n" + transform + "\nfee = 500 if days > 30 else 0\n")
    mutant = candidate.replace('days > 30', 'days >= 30')
    rule = RuleContract(id='R', description='Overdue penalty', cobol_lines=(1,), python_lines=(5,),
                        condition='overdue days exceed threshold', expected_behavior='penalty')
    assert _boundary(candidate, mutant, 5, [rule]) is None


@pytest.mark.parametrize('field', ['balance', 'rate'])
def test_negative_zero_threshold_keeps_the_valid_unsigned_zero_boundary(field):
    seed = parse_record('L1|100.00|5.00|10')
    records = [parse_record(text) for text in _deterministic(
        [seed], field, Decimal('-0.00'), ProtocolSpec())]
    values = [getattr(record, field) for record in records]
    assert values == [Decimal('0.00'), Decimal('0.01')]
    assert not values[0].is_signed()


@pytest.mark.parametrize('prefix', [
    'def len(value):\n    return 0\n',
    'from custom_helpers import size as len\n',
    'len = lambda value: 0\n',
    'def helper(len):\n    pass\n',
])
def test_split_nonempty_invariant_is_not_assumed_for_shadowed_len(prefix):
    source = prefix + ("line = input()\nparts = line.split('|')\n"
                       "balance = parts[1] if len(parts) > 1 else ''\n")
    assert _split_parts(ast.parse(source), {'balance': 'balance'}) == set()


UNVERIFIED = ('Automatic AST mapping unavailable or ambiguous; supplied Python anchors '
              'remain unverified, with no inferred replacements.')


def test_unverified_semantic_anchors_leave_mutations_unmapped_without_dropping_them():
    candidate = 'def fee(days):\n    return 500 if days > 30 else 0\n'
    rule = RuleContract(id='R', description='Unverified fixture', cobol_lines=(1,), python_lines=(2,),
                        condition='unknown', expected_behavior='unknown', uncertainties=(UNVERIFIED,))
    plans = generate_mutants(candidate, [rule], budget=Budget(max_mutants=3))
    assert len(plans) == 3
    assert all(plan.rule_ids == () for plan in plans)
    assert _boundary(candidate, candidate.replace(' > ', ' >= '), 2, [rule]) is None


def test_unverified_refined_mapping_cannot_authorize_generation_or_model_context():
    from test_gaps import Runtime, setup
    candidate, artifacts, cases, rules = setup()
    rules = [rule.model_copy(update={'uncertainties': (UNVERIFIED,)}) for rule in rules]
    gateway = ScriptedGemini([])
    result = strengthen('synthetic COBOL\n', candidate, artifacts, cases, rules, ProtocolSpec(),
                        gemini=gateway, execute=Runtime(), policy=ComparisonPolicy(), budget=Budget())
    assert not gateway.prompts and not result.generated_tests
    assert any('unverified' in note for note in result.remaining_gaps)
