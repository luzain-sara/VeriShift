"""Static plan-selection checks using synthetic source, never candidate execution."""
import ast

import pytest

from app.pipeline.contracts import Budget, RuleContract, source_sha256
from app.pipeline.mutation import _generate_mutants, generate_mutants


FINANCE = '''import sys
from decimal import Decimal
count = 0
line = sys.stdin.readline()
parts = line.split("|")
loan_id = parts[0] if len(parts) > 0 else ""
balance_text = parts[1] if len(parts) > 1 else ""
rate_text = parts[2] if len(parts) > 2 else ""
days_text = parts[3] if len(parts) > 3 else ""
bal_dec = Decimal(balance_text)
rate_dec = Decimal(rate_text)
days_dec = Decimal(days_text)
if bal_dec < 0 or rate_dec < 0 or rate_dec > 100 or days_dec < 0:
    valid = False
if bal_dec > 0:
    interest = bal_dec * rate_dec / Decimal('100')
    if days_dec > 30:
        penalty = Decimal('500')
total = bal_dec + interest + penalty
count += 1
'''


def fixture_rules(source):
    lines = source.splitlines()
    def anchors(*fragments):
        return tuple(sorted({i for i, line in enumerate(lines, 1)
                             if any(fragment in line for fragment in fragments)}))
    sets = {
        'R-001': anchors('parts[0]', 'parts[1]', 'parts[2]', 'parts[3]'),
        'R-002': anchors('valid = False', 'if bal_dec <'),
        'R-003': anchors('if bal_dec >', 'interest ='),
        'R-004': anchors('if days_dec >', 'penalty ='),
        'R-005': anchors('total ='),
        'R-006': anchors('count =', 'count +='),
    }
    return [RuleContract(id=identifier, description='Synthetic source-linked fixture',
                         cobol_lines=(1,), python_lines=values, condition='fixture',
                         expected_behavior='fixture') for identifier, values in sets.items()]


@pytest.mark.parametrize('shift', ['', '# shifted fixture\n\n\n'])
def test_six_slots_cover_financial_rule_sites_before_repeated_variants(shift):
    source = shift + FINANCE
    plans = generate_mutants(source, fixture_rules(source), budget=Budget(max_mutants=6))
    assert len(plans) == 6
    assert {identifier for plan in plans for identifier in plan.rule_ids} == {'R-002', 'R-003', 'R-004'}
    assert all(plan.operator == 'comparison_boundary' for plan in plans)
    assert any('days_dec >= 30' in plan.source for plan in plans)
    assert not any('len(parts) >=' in plan.source or 'count = 1' in plan.source for plan in plans)
    changed_sites = set()
    original = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Compare)]
    for plan in plans:
        changed = [node for node in ast.walk(ast.parse(plan.source)) if isinstance(node, ast.Compare)]
        differences = [(a.lineno, a.col_offset) for a, b in zip(original, changed)
                       if ast.dump(a) != ast.dump(b)]
        assert len(differences) == 1
        changed_sites.add(differences[0])
        assert plan.id == 'M-' + source_sha256(plan.source)[:16]
    assert len(changed_sites) == 6


def test_renamed_fields_keep_priority_without_literal_alias_dependency():
    source = FINANCE.replace('bal_dec', 'principal_value').replace('rate_dec', 'annual_percentage').replace('days_dec', 'late_duration')
    # Mapping follows source locations, not identifiers; conversions retain protocol provenance.
    rules = fixture_rules(FINANCE)
    plans = generate_mutants(source, rules, budget=Budget(max_mutants=6))
    assert len(plans) == 6
    assert any('late_duration >= 30' in plan.source for plan in plans)
    assert {identifier for plan in plans for identifier in plan.rule_ids} == {'R-002', 'R-003', 'R-004'}


def test_static_guard_classification_preserves_rejection_coverage_limitation():
    rules = fixture_rules(FINANCE)
    plans, notes = _generate_mutants(FINANCE, rules, budget=Budget(max_mutants=40))
    assert any('globally-equivalent' in note and 'line 6' in note for note in notes)
    assert any('supported-domain-equivalent' in note and 'malformed-record behavior unresolved' in note for note in notes)
    assert not any('len(parts) >= 0' in plan.source or 'len(parts) > -1' in plan.source for plan in plans)
    # A guard edit that changes behavior for valid four-field input remains available.
    assert any('len(parts) > 4' in plan.source for plan in plans)


def test_stable_selection_and_shared_budget_do_not_regenerate_more_mutants():
    rules = fixture_rules(FINANCE)
    budget = Budget(max_mutants=6)
    first = generate_mutants(FINANCE, rules, budget=budget)
    second = generate_mutants(FINANCE, rules, budget=budget)
    assert second == [] and budget.used['mutants'] == 6
    again = generate_mutants(FINANCE, rules, budget=Budget(max_mutants=6))
    assert [(plan.id, plan.source) for plan in first] == [(plan.id, plan.source) for plan in again]


def test_mutable_split_list_has_no_invented_nonempty_invariant():
    source = FINANCE.replace('parts = line.split("|")', 'parts = line.split("|")\nparts.clear()')
    plans, notes = _generate_mutants(source, fixture_rules(source), budget=Budget(max_mutants=40))
    assert not any('globally-equivalent' in note for note in notes)
    assert any('len(parts) >= 0' in plan.source for plan in plans)
