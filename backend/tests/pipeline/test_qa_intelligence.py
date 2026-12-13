"""Final QA uses static fixtures and provider doubles only; no generated code executes."""
import pytest

from app.pipeline.contracts import Budget, ProtocolSpec, RuleContract
from app.pipeline.intelligence import IntelligenceError, modernize
from app.pipeline.semantics import field_provenance
from app.pipeline.testing import ScriptedGemini
from test_intelligence import Answer, fake_gateway, payload


@pytest.mark.parametrize('operation', [
    'parts.reverse()',
    'parts[1] = parts[3]',
    'alias = parts\nalias.clear()',
    'unknown_helper(parts)',
])
def test_mutated_or_escaping_split_list_has_no_invented_field_positions(operation):
    source = ("line = input()\nparts = line.split('|')\n" + operation +
              '\nprincipal = parts[1]\npercentage = parts[2]\nelapsed = parts[3]\n')
    fields = field_provenance(source)
    assert not {'principal', 'percentage', 'elapsed'} & fields.keys()


@pytest.mark.parametrize('prefix,parse', [
    ('def input():\n    return "fixed text"\n', 'int'),
    ('def int(text):\n    return 99\n', 'int'),
    ('from decimal import Decimal\ndef Decimal(text):\n    return 99\n', 'Decimal'),
])
def test_shadowed_producer_or_converter_is_not_treated_as_builtin(prefix, parse):
    source = prefix + "line = input()\nparts = line.split('|')\nelapsed = " + parse + '(parts[3])\n'
    assert 'elapsed' not in field_provenance(source)


def test_shadowed_sys_does_not_establish_stdin_provenance():
    source = "import sys\nsys = arbitrary_object\nline = sys.stdin.readline()\nparts = line.split('|')\nelapsed = int(parts[3])\n"
    assert 'elapsed' not in field_provenance(source)


@pytest.mark.parametrize('change', [
    'parse_num = unknown_callable\n',
    '',
])
def test_rebound_or_decorated_parser_does_not_establish_field_conversion(change):
    prefix = ('from decimal import Decimal\n' + ('' if change else '@unknown_decorator\n') +
              'def parse_num(text):\n    return Decimal(text)\n' + change)
    source = prefix + "line = input()\nparts = line.split('|')\nelapsed = parse_num(parts[3])\n"
    assert 'elapsed' not in field_provenance(source)


@pytest.mark.parametrize('overwrite', [
    'for elapsed in [0]:\n    pass',
    'def elapsed():\n    return 0',
    'try:\n    pass\nexcept Exception as elapsed:\n    pass',
])
def test_nonassignment_bindings_invalidate_field_roles(overwrite):
    source = "line = input()\nparts = line.split('|')\nelapsed = int(parts[3])\n" + overwrite + '\n'
    assert 'elapsed' not in field_provenance(source)


def test_whitespace_only_generated_rule_id_is_rejected():
    data = payload()
    data['rules'][0]['id'] = '   '
    with pytest.raises(IntelligenceError) as caught:
        modernize('source', ProtocolSpec(), [], gemini=ScriptedGemini([data]), budget=Budget())
    assert caught.value.code == 'source_mapping'


def test_duplicate_hint_ids_fail_before_any_provider_request():
    hint = RuleContract(id='R1', description='Input rule', cobol_lines=(1,),
                        condition='input', expected_behavior='preserve')
    gateway = ScriptedGemini([payload()])
    budget = Budget()
    with pytest.raises(ValueError, match='unique'):
        modernize('source', ProtocolSpec(), [hint, hint], gemini=gateway, budget=budget)
    assert not gateway.prompts and budget.used.get('api_calls', 0) == 0


def test_response_text_accessor_failure_is_sanitized_without_retry():
    class BrokenResponse:
        @property
        def text(self):
            raise RuntimeError('SYNTHETIC_SECRET_SENTINEL')

    gateway, models = fake_gateway([BrokenResponse()])
    with pytest.raises(IntelligenceError) as caught:
        gateway.generate('input', Answer, budget=Budget(), max_tokens=2000)
    assert caught.value.code == 'invalid_response'
    assert 'SYNTHETIC_SECRET_SENTINEL' not in str(caught.value)
    assert caught.value.__suppress_context__ and len(models.calls) == 1
