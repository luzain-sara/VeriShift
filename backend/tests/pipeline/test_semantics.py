"""Static provenance/mapping regressions. Fixture programs are never executed."""
import pytest

from app.pipeline.contracts import RuleContract, source_sha256
from app.pipeline.semantics import field_provenance, refine_mappings


def program(*, principal='bal_dec', apr='rate_dec', elapsed='days_dec', shift=0, threshold=30):
    return '\n' * shift + f'''import sys
from decimal import Decimal, ROUND_HALF_UP
def parse_num(text):
    try:
        return Decimal(text.strip())
    except Exception:
        return None
def main():
    count = 0
    while True:
        line = sys.stdin.readline().rstrip("\\n")
        if line == "END":
            break
        parts = line.split("|")
        ident = parts[0] if len(parts) > 0 else ""
        raw_a = parts[1] if len(parts) > 1 else ""
        raw_b = parts[2] if len(parts) > 2 else ""
        raw_c = parts[3] if len(parts) > 3 else ""
        valid = True
        if not ident.strip():
            valid = False
        {principal} = parse_num(raw_a)
        {apr} = parse_num(raw_b)
        {elapsed} = parse_num(raw_c)
        if {principal} is None or {apr} is None or {elapsed} is None:
            valid = False
        if valid:
            if {principal} < 0 or {apr} < 0 or {apr} > 100 or {elapsed} < 0:
                valid = False
        if not valid:
            print("RESULT|REJECTED")
        else:
            accrued = Decimal('0.00')
            surcharge = Decimal('0.00')
            if {principal} > 0:
                accrued = ({principal} * {apr} / Decimal('100')).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
                if {elapsed} > {threshold}:
                    surcharge = Decimal('500.00')
            payable = ({principal} + accrued + surcharge).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
        count += 1
    print("BATCH_COMPLETE")
    print(f"RECORDS_PROCESSED|{{count:04d}}")
'''


def rules():
    # Deliberately unrelated IDs and bad but in-bounds supplied anchors.
    return [RuleContract(id=f'example-{name}', description=description,
                         cobol_lines=(1,), python_lines=(1,), condition=condition,
                         expected_behavior=behavior)
            for name, description, condition, behavior in [
                ('input', 'Input record validation', 'Nonempty ID and numeric fields', 'Reject non-numeric fields'),
                ('range', 'Numeric range validation', 'Nonnegative values and rate <= 100', 'Reject negative values'),
                ('interest', 'Interest calculation', 'Positive balance', 'Calculate balance multiplied by rate divided by 100'),
                ('penalty', 'Overdue penalty', 'Positive balance and days > threshold', 'Apply fixed penalty'),
                ('total', 'Total due calculation', 'Valid record', 'Add outstanding balance, interest and penalty'),
                ('batch', 'Batch record processing', 'Until END marker', 'Count each processed record'),
            ]]


@pytest.mark.parametrize('principal,apr,elapsed,shift', [
    ('bal_dec', 'rate_dec', 'days_dec', 0),
    ('principal_amount', 'percentage', 'elapsed_time', 11),
])
def test_ast_roles_refine_bad_mappings_without_line_or_variable_name_assumptions(principal, apr, elapsed, shift):
    source = program(principal=principal, apr=apr, elapsed=elapsed, shift=shift, threshold=45)
    digest = source_sha256(source)
    fields = field_provenance(source)
    assert fields[principal] == 'balance' and fields[apr] == 'rate' and fields[elapsed] == 'days'
    refined = {r.id: r for r in refine_mappings('* Synthetic COBOL source\n', source, rules())}
    line = lambda snippet: next(i for i, text in enumerate(source.splitlines(), 1) if snippet in text)
    assert line(f'{apr} > 100') in refined['example-range'].python_lines
    assert line(f'accrued = ({principal}') in refined['example-interest'].python_lines
    assert line(f'if {elapsed} > 45:') in refined['example-penalty'].python_lines
    assert line('surcharge = Decimal(\'500.00\')') in refined['example-penalty'].python_lines
    assert line(f'payable = ({principal}') in refined['example-total'].python_lines
    assert line('if line == "END":') in refined['example-batch'].python_lines
    assert line('count += 1') in refined['example-batch'].python_lines
    assert all(any('Automatic AST mapping (' in note for note in rule.uncertainties) for rule in refined.values())
    assert source_sha256(source) == digest  # static inspection never alters the candidate


def test_tuple_destructuring_and_conversion_provenance():
    source = '''import sys
from decimal import Decimal
line = sys.stdin.readline()
ident, a, b, c = line.split('|')
a, b, c = Decimal(a), Decimal(b), int(c)
'''
    fields = field_provenance(source)
    assert fields == {'ident': 'loan_id', 'a': 'balance', 'b': 'rate', 'c': 'days'}


def test_arbitrary_transform_helper_is_not_treated_as_field_preserving():
    source = program().replace('return Decimal(text.strip())', 'return Decimal(text.strip()) * 2')
    fields = field_provenance(source)
    assert 'raw_a' in fields and 'bal_dec' not in fields
    refined = refine_mappings('* source', source, rules())
    interest = next(r for r in refined if r.id == 'example-interest')
    assert interest.python_lines == (1,)
    assert any('unverified' in note for note in interest.uncertainties)


def test_conflicting_field_assignments_are_not_guessed():
    source = "line = input()\nparts = line.split('|')\nvalue = parts[1]\nvalue = parts[2]\n"
    assert 'value' not in field_provenance(source)


@pytest.mark.parametrize('overwrite', ['value = helper(value)', 'value = value * 2', 'value += 1'])
def test_unknown_or_destructive_overwrite_invalidates_transitive_aliases(overwrite):
    source = "line = input()\nparts = line.split('|')\nvalue = parts[3]\nalias = value\n" + overwrite + '\n'
    fields = field_provenance(source)
    assert 'value' not in fields and 'alias' not in fields


def test_same_spelled_names_in_other_function_scopes_do_not_invent_provenance():
    source = "line = input()\nparts = line.split('|')\nvalue = parts[3]\ndef unrelated(value):\n    return value > 30\n"
    assert 'value' not in field_provenance(source)


def test_identity_conversion_after_field_binding_retains_provenance():
    source = "line = input()\nparts = line.split('|')\nvalue = parts[3]\nvalue = int(value)\nalias = value\n"
    fields = field_provenance(source)
    assert fields['value'] == fields['alias'] == 'days'


def test_arbitrary_conditional_field_replacement_is_not_identity_provenance():
    source = "line = input()\nparts = line.split('|')\nvalue = parts[3] if arbitrary_flag else ''\n"
    assert 'value' not in field_provenance(source)


def test_unknown_rule_context_retains_only_explicit_unverified_supplied_anchors():
    rule = RuleContract(id='opaque', description='Opaque external operation', cobol_lines=(1,),
                        python_lines=(2,), condition='unknown', expected_behavior='unknown')
    refined = refine_mappings('* source', 'x = 1\ny = 2\n', [rule])[0]
    assert refined.python_lines == (2,)
    assert any('supplied Python anchors remain unverified' in note for note in refined.uncertainties)


def test_bounds_are_preserved_for_unverified_supplied_mapping():
    rule = RuleContract(id='opaque', description='Opaque', cobol_lines=(1,), python_lines=(99,),
                        condition='unknown', expected_behavior='unknown')
    with pytest.raises(ValueError, match='Python mapping outside source'):
        refine_mappings('* source', 'pass\n', [rule])
