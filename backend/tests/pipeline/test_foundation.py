from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from app.schemas import ExecuteRequest, ExecuteResponse, ExecResult, Run, RunResultsUpdate, TestCase
from app.reports import GeneratedTest, MutationReport
from app.pipeline.adapters import (LoanRecord, UnsupportedInput, initial_cases, parse_record,
                                   parse_transcript, rule_contracts, serialize_records)
from app.pipeline.contracts import (Budget, BudgetExceeded, Executor, GapResult, GeminiGateway,
                                    Modernization, MutationArtifacts, ProtocolSpec, RuleContract,
                                    RunStore, TestWitness, source_sha256)
from app.pipeline.testing import MemoryRunStore, ScriptedExecutor, ScriptedGemini

ROOT = Path(__file__).resolve().parents[3]
LEGACY = ROOT / '.integration/legacy'


def load(path):
    return json.loads((LEGACY / path).read_text(encoding='utf-8'))


def test_authoritative_types_and_allowed_fixtures():
    cases = initial_cases(load('evaluation/initial_tests.json'))
    assert len(cases) == 10 and all(type(c) is TestCase for c in cases)
    assert cases[0].stdin == 'L001|10000.00|5.00|10\nEND\n'
    assert all(c.origin == 'initial' and not c.files and not c.output_files for c in cases)
    source = (LEGACY / 'samples/loan_processing.cob').read_text(encoding='utf-8')
    rules = rule_contracts(load('samples/business_rules.json'), source)
    assert len(rules) == 6 and rules[0].id == 'R-001'
    assert rules[0].cobol_lines == (48, 60, 62, 78)
    assert rules[0].public_metadata()['id'] == 'R-001'


@pytest.mark.parametrize('change', ['duplicate', 'heldout', 'bad_record'])
def test_bad_initial_fixtures(change):
    fixture = load('evaluation/initial_tests.json')
    if change == 'duplicate':
        fixture['tests'].append(deepcopy(fixture['tests'][0]))
    elif change == 'heldout':
        fixture['tests'][0]['origin'] = 'heldout'  # synthetic metadata, no held-out assets
    else:
        fixture['tests'][0]['input'] = 'L1|1.00|2.00|1\nEND'
    with pytest.raises(ValueError):
        initial_cases(fixture)


@pytest.mark.parametrize('text', [
    'TOOLONGID11|1|2|3', 'L1|1e2|2|3', 'L1|NaN|2|3', 'L1|1.001|2|3',
    'L1|-0.00|2|3', 'L1|1|100.01|3', 'L1|1|2|3.5', 'L1|1|2|10000',
    'L1|499999750.00|100|31', 'L1|1|2|3|extra', 'L1|1|2| 3', 'L1|1|2|-1',
    'L1|1|2|3\nEND', 'Lé|1|2|3',
])
def test_unsupported_inputs(text):
    with pytest.raises(ValueError):
        parse_record(text)


def test_decimal_domain_and_serialization():
    record = parse_record('L1|499999749.99|100.00|9999')
    assert isinstance(record.balance, Decimal)
    assert serialize_records([record]) == 'L1|499999749.99|100.00|9999\nEND\n'
    with pytest.raises(ValidationError):
        LoanRecord(loan_id='L1', balance=0.1, rate='1', days=1)
    with pytest.raises(ValidationError):
        LoanRecord(loan_id='L1', balance='1', rate='1', days=True)
    with pytest.raises(ValueError):
        serialize_records([])
    with pytest.raises(ValueError):
        serialize_records([record, record], ProtocolSpec(max_records=1))
    with pytest.raises(ValueError):
        record.wire(ProtocolSpec(max_balance=Decimal('100')))


TRANSCRIPT = ('ENTER RECORD: ID|BALANCE|RATE|DAYS\n'
              'RESULT|L1|SUCCESS|5.00|500.00|605.00\n'
              'ENTER RECORD: ID|BALANCE|RATE|DAYS\n'
              'BATCH_COMPLETE\nRECORDS_PROCESSED|0001\n')


def test_transcript_keeps_raw_and_exact_cents():
    parsed = parse_transcript(TRANSCRIPT, 1)
    assert parsed.raw == TRANSCRIPT and parsed.count == 1
    assert parsed.records[0].total == Decimal('605.00')
    rejected = TRANSCRIPT.replace('SUCCESS|5.00|500.00|605.00', 'REJECTED|0.00|0.00|0.00')
    assert parse_transcript(rejected, 1).records[0].status == 'REJECTED'


@pytest.mark.parametrize('transcript', [
    TRANSCRIPT.replace('0001', '1'), TRANSCRIPT.replace('\n', '\r\n'),
    TRANSCRIPT + 'extra\n', TRANSCRIPT.rstrip('\n'), TRANSCRIPT.replace('5.00', '5.0'),
    TRANSCRIPT.replace('ENTER RECORD:', 'PROMPT:', 1),
    TRANSCRIPT.replace('SUCCESS', 'REJECTED'),
])
def test_transcript_rejects_unapproved_format(transcript):
    with pytest.raises(ValueError):
        parse_transcript(transcript, 1)


def rule(**updates):
    return RuleContract(id='R1', description='rule', cobol_lines=(1,),
                        condition='positive', expected_behavior='rounded', **updates)


def test_source_maps_and_generation_validation():
    rule(python_lines=(2,)).validate_sources('line\n', 'a\nb\n')
    with pytest.raises(ValueError):
        rule(python_lines=(2,)).validate_sources('line', 'a')
    with pytest.raises(ValueError):
        rule().validate_sources('')
    for lines in [(0,), (2, 1), (1, 1)]:
        with pytest.raises(ValidationError):
            RuleContract(id='R', description='d', cobol_lines=lines, condition='c', expected_behavior='e')
    with pytest.raises(ValueError):
        Modernization(explanation='x', candidate='pass', rules=(rule(), rule())).validate_sources('line')
    with pytest.raises(ValidationError):
        Modernization(explanation='x', candidate='pass', rules=(), unexpected='x')


def test_budget_atomic_limits_walltime_and_timeout():
    clock = [0.0]
    budget = Budget(max_api_calls=1, max_tokens=10, wall_seconds=2, clock=lambda: clock[0])
    with pytest.raises(BudgetExceeded):
        budget.reserve(api_calls=1, tokens=11)
    assert budget.used == {}
    budget.reserve(api_calls=1, tokens=10)
    assert budget.used['tokens'] == 10 and budget.timeout() == 2
    with pytest.raises(BudgetExceeded):
        budget.reserve(api_calls=1)
    clock[0] = 2
    with pytest.raises(BudgetExceeded):
        budget.reserve()
    with pytest.raises(ValueError):
        Budget(max_mutants=-1)
    with pytest.raises(ValueError):
        Budget(wall_seconds=float('inf'))
    with pytest.raises(ValueError):
        Budget().reserve(tokens=-1)


@pytest.mark.parametrize('name', ['api_calls', 'tokens', 'executions', 'mutants', 'proposals', 'repairs'])
def test_every_budget_limit(name):
    budget = Budget(**{'max_' + name: 0})
    with pytest.raises(BudgetExceeded):
        budget.reserve(**{name: 1})


def test_budget_is_shared_and_thread_safe():
    budget = Budget(max_executions=5)
    def reserve(_):
        try:
            budget.reserve(executions=1)
            return True
        except BudgetExceeded:
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(reserve, range(25))) == 5
    snapshot = budget.used
    snapshot['executions'] = 0
    assert budget.used['executions'] == 5


def test_scripted_interfaces_are_validated_bounded_and_mock():
    request = ExecuteRequest(language='python', source='pass', test_cases=[TestCase(id='T')])
    response = ExecuteResponse(language='python', results=[ExecResult(test_case_id='T', status='ok')])
    execute = ScriptedExecutor([(request, response)])
    assert isinstance(execute, Executor)
    result = execute(request, budget=Budget())
    assert result.results[0].execution_mode == 'mock'
    assert response.results[0].execution_mode == 'docker'  # caller data unchanged
    with pytest.raises(AssertionError):
        execute(request, budget=Budget())
    gemini = ScriptedGemini([{'explanation': 'synthetic', 'candidate': 'pass', 'rules': []}])
    assert isinstance(gemini, GeminiGateway)
    budget = Budget(max_api_calls=1, max_tokens=10)
    output = gemini.generate('prompt', Modernization, budget=budget, max_tokens=10)
    assert output.candidate == 'pass' and budget.used['api_calls'] == 1
    with pytest.raises(BudgetExceeded):
        gemini.generate('retry', Modernization, budget=budget, max_tokens=1)
    with pytest.raises(ValidationError):
        ScriptedGemini([{'candidate': 'pass'}]).generate('p', Modernization, budget=Budget(), max_tokens=1)


def test_scripted_executor_refuses_wrong_evidence():
    request = ExecuteRequest(language='python', source='pass', test_cases=[TestCase(id='T')])
    response = ExecuteResponse(language='python', results=[ExecResult(test_case_id='other', status='ok')])
    with pytest.raises(ValueError):
        ScriptedExecutor([(request, response)])(request, budget=Budget())


def test_mutant_hash_and_candidate_integrity():
    candidate, source = 'x = 1', 'x = 2'
    payload = dict(execution_mode='mock', candidate_sha256=source_sha256(candidate), total=1,
                   killed=0, survived=1, timeout=0, invalid=0, score=0,
                   mutants=[dict(id='M1', operator='constant', line=1, description='synthetic',
                                 source_sha256=source_sha256(source), status='survived')])
    report = MutationReport(**payload)
    artifact = MutationArtifacts(report=report, sources={'M1': source})
    artifact.validate_candidate(candidate)
    with pytest.raises(ValueError):
        artifact.validate_candidate('edited')
    with pytest.raises(ValidationError):
        MutationArtifacts(report=report, sources={'M1': 'wrong'})
    with pytest.raises(ValidationError):
        MutationArtifacts(report=report, sources={})


def test_generated_acceptance_needs_complete_evidence():
    case = TestCase(id='G1', stdin='L1|1.00|0.00|0\nEND\n', origin='generated')
    generated = GeneratedTest(id='G1', case=case, target_mutant_ids=['M1'], cobol_status='ok',
                              kills_target=True, accepted=True, reason='synthetic contract example')
    with pytest.raises(ValidationError):
        GapResult(cases=(case,), generated_tests=(generated,))
    result = ExecResult(test_case_id='G1', status='ok', execution_mode='mock', stdout='baseline')
    mutant = result.model_copy(update={'stdout': 'different'})
    witness = TestWitness(case_id='G1', cobol=result, candidate=result, mutants={'M1': mutant})
    assert GapResult(cases=(case,), generated_tests=(generated,), witnesses=(witness,)).cases == (case,)
    with pytest.raises(ValidationError):
        TestWitness(case_id='G1', cobol=result, candidate=result.model_copy(update={'execution_mode': 'docker'}), mutants={})
    with pytest.raises(ValidationError):
        GapResult(cases=(case,), generated_tests=(generated,), witnesses=(
            witness.model_copy(update={'cobol': result.model_copy(update={'truncated': True})}),))


def test_memory_store_reuses_public_models_and_isolates_copies():
    run = Run(id=1, name='contract', cobol_source='source', status='pending', created_at='2026-12-12T00:00:00Z')
    store = MemoryRunStore([run])
    assert isinstance(store, RunStore)
    updated = store.update(1, RunResultsUpdate(status='running'))
    assert updated.status == 'running' and run.status == 'pending'
    updated.name = 'changed outside'
    assert store.get(1).name == 'contract'
    with pytest.raises(ValueError):
        store.update(1, RunResultsUpdate(mutation={'schema_version': '2'}))

def test_rule_fixture_rejects_invalid_mapping_and_duplicate_ids():
    source = (LEGACY / 'samples/loan_processing.cob').read_text(encoding='utf-8')
    fixture = load('samples/business_rules.json')
    fixture['rules'][0]['source_lines'] = [9999]
    with pytest.raises(ValueError):
        rule_contracts(fixture, source)
    fixture = load('samples/business_rules.json')
    fixture['rules'].append(deepcopy(fixture['rules'][0]))
    with pytest.raises(ValueError):
        rule_contracts(fixture, source)


def test_no_claimed_kill_for_identical_outputs():
    case = TestCase(id='G', origin='generated')
    result = ExecResult(test_case_id='G', status='ok', execution_mode='mock')
    generated = GeneratedTest(id='G', case=case, target_mutant_ids=['M'], cobol_status='ok',
                              kills_target=True, accepted=True, reason='synthetic')
    witness = TestWitness(case_id='G', cobol=result, candidate=result, mutants={'M': result})
    with pytest.raises(ValueError, match='identical'):
        GapResult(cases=(case,), generated_tests=(generated,), witnesses=(witness,))


def test_prepare_is_allowlisted_idempotent_and_never_overwrites(tmp_path, monkeypatch):
    import importlib.util
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location('prepare_foundation', ROOT / 'tools/prepare_foundation.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []
    def git(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=args[-1].encode())
    monkeypatch.setattr(module.subprocess, 'run', git)
    module.prepare(tmp_path)
    module.prepare(tmp_path)
    allowed = {module.BACKEND_COMMIT + ':' + p for p in module.SCHEMAS}
    allowed |= {module.LEGACY_COMMIT + ':' + p for p in module.FIXTURES}
    assert {call[-1] for call in calls} == allowed
    assert all(call[:2] == ['git', 'show'] for call in calls)
    target = tmp_path / 'backend/app/schemas.py'
    target.write_text('existing teammate work', encoding='utf-8')
    with pytest.raises(RuntimeError, match='Refusing to overwrite'):
        module.prepare(tmp_path)
    assert target.read_text() == 'existing teammate work'
