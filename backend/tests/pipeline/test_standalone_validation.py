"""Offline harness tests; generated code is parsed by existing doubles, never executed."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.pipeline.contracts import Budget, BudgetExceeded, source_sha256
from app.pipeline.testing import ScriptedGemini
from app.schemas import ExecuteRequest, ExecResult, RunCreate
from test_core_integration import SyntheticLoanRuntime, candidate_source, quoted

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location('validate_core', ROOT / 'tools/validate_core.py')
h = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(h)


@pytest.fixture
def inputs(tmp_path):
    from prepare_dataset import prepare_dataset
    prepared_root = tmp_path / 'prepared'
    prepare_dataset(output=prepared_root / '.integration/dataset-df13c35')
    return h.load_inputs(prepared_root)


@pytest.fixture
def artifacts(tmp_path):
    return h.Artifacts(tmp_path / 'artifacts')


def test_full_mock_harness_preserves_artifacts_and_stage_functions(inputs, artifacts):
    payload, manifest = inputs
    gemini, execute = h.mock_dependencies(payload)
    original_verify = h.orchestration.verify
    budget = Budget(**h.LIMITS)
    run = h.run_validation(payload, manifest, gateway=gemini, execute=execute, artifacts=artifacts, budget=budget)
    assert h.orchestration.verify is original_verify
    assert run.status == 'completed' and run.evidence['execution_mode'] == 'mock'
    assert run.verification['matched'] > 10 and run.verification['mismatched'] == 0
    assert run.mutation['total'] == 6
    # Corrected threshold ordering also exercises the shifted-comparison boundary.
    assert run.mutation['survived'] == 3 and run.mutation['killed'] == 3
    before = json.loads((artifacts.output / 'mutation-before-strengthening.json').read_text())
    assert before['survived'] == 6 and before['killed'] == 0
    kinds = {event['kind'] for event in artifacts.events}
    assert {'gemini-QuotedModernization', 'verify', 'mutate', 'strengthen', 'retest_mutations'} <= kinds
    for name in ('candidate.py', 'original.cob', 'verification-baseline.json',
                 'mutation-before-strengthening.json', 'evidence-final.json', 'business-rules.json',
                 'suite-initial.json', 'suite-strengthened.json', 'budget-configured.json',
                 'budget-consumed.json', 'review.json', 'dataset-provenance.json'):
        assert (artifacts.output / name).is_file()
    assert (artifacts.output / 'candidate.py').read_text() == run.python_source
    assert json.loads((artifacts.output / 'unresolved-discrepancies.json').read_text()) == []
    assert all(result['execution_mode'] == 'mock' for case in run.verification['cases']
               for result in (case['cobol'], case['python']))
    assert budget.used['api_calls'] == 1 and budget.used['repairs'] == 0


def test_actual_discrepancy_uses_existing_bounded_repair_and_reverification(inputs, artifacts):
    payload, manifest = inputs
    gemini, execute = h.mock_dependencies(payload)
    modern = gemini.payloads.popleft()
    modern['candidate'] = candidate_source(70)
    modern['rules'] = [quoted(r, modern['candidate']) for r in modern['rules']]
    gemini = ScriptedGemini([modern, {'candidate': candidate_source(30), 'reason': 'Synthetic repair'}])
    budget = Budget(**h.LIMITS)
    run = h.run_validation(payload, manifest, gateway=gemini, execute=execute, artifacts=artifacts, budget=budget)
    assert run.verification['mismatched'] == 0 and run.python_source == candidate_source(30)
    assert budget.used['repairs'] == 1 and budget.used['api_calls'] == 2
    baseline = json.loads((artifacts.output / 'verification-baseline.json').read_text())
    assert baseline['mismatched'] > 0
    assert payload.test_cases[2].stdin in json.loads(gemini.prompts[1].split('UNTRUSTED_INPUT_JSON:\n')[1])['evidence']['actual_discrepancies'][0]['case']['stdin']
    assert all(not rule['python_lines'] for rule in run.business_rules)
    history = json.loads((artifacts.output / 'repair-history.json').read_text())
    assert history[0]['after_sha256'] == source_sha256(run.python_source)


def test_gap_only_discrepancy_is_retained_when_repair_is_disabled(inputs, artifacts, monkeypatch):
    from app.pipeline.contracts import GapResult, TestWitness
    from app.reports import GeneratedTest
    payload, manifest = inputs
    gemini, execute = h.mock_dependencies(payload)
    diagnostic = h.TestCase(id='G-diagnostic', stdin='L001|100.00|5.00|31\nEND\n', origin='generated')
    gap = GapResult(cases=tuple(payload.test_cases), generated_tests=(GeneratedTest(
        id=diagnostic.id, case=diagnostic, target_mutant_ids=['M-synthetic'], rule_ids=['R-004'],
        accepted=False, kills_target=False, cobol_status='ok', reason='Synthetic actual candidate discrepancy'),),
        witnesses=(TestWitness(case_id=diagnostic.id,
            cobol=ExecResult(test_case_id=diagnostic.id, status='ok', stdout='oracle', execution_mode='mock'),
            candidate=ExecResult(test_case_id=diagnostic.id, status='ok', stdout='different', execution_mode='mock'),
            mutants={}),))
    monkeypatch.setattr(h.orchestration, 'strengthen', lambda *args, **kwargs: gap)
    run = h.run_validation(payload, manifest, gateway=gemini, execute=execute, artifacts=artifacts,
                           budget=Budget(**(h.LIMITS | {'max_repairs': 0})))
    assert run.verification['mismatched'] == 0  # diagnostic proposal was not accepted into the suite
    unresolved = json.loads((artifacts.output / 'unresolved-discrepancies.json').read_text())
    assert unresolved[0]['case']['stdin'] == diagnostic.stdin
    assert unresolved[0]['case_id'] == diagnostic.id


def test_unchanged_repair_stops_at_shared_limit_and_preserves_discrepancy(inputs, artifacts):
    payload, manifest = inputs
    gemini, execute = h.mock_dependencies(payload)
    modern = gemini.payloads.popleft()
    modern['candidate'] = candidate_source(70)
    modern['rules'] = [quoted(r, modern['candidate']) for r in modern['rules']]
    gemini = ScriptedGemini([modern, {'candidate': candidate_source(70), 'reason': 'Synthetic unchanged repair'}])
    budget = Budget(**h.LIMITS)
    run = h.run_validation(payload, manifest, gateway=gemini, execute=execute, artifacts=artifacts, budget=budget)
    assert run.verification['mismatched'] > 0 and budget.used['repairs'] == 1
    assert budget.used['api_calls'] == 2
    assert json.loads((artifacts.output / 'unresolved-discrepancies.json').read_text())


@pytest.mark.parametrize('status', ['infra_error', 'timeout'])
def test_incomplete_runtime_never_triggers_repair(inputs, artifacts, status):
    payload, manifest = inputs
    gemini, _ = h.mock_dependencies(payload)

    def unavailable(request, *, budget):
        budget.reserve(executions=len(request.test_cases))
        return h.ExecuteResponse(language=request.language, results=[
            ExecResult(test_case_id=c.id, status=status, execution_mode='mock') for c in request.test_cases])

    budget = Budget(**h.LIMITS)
    run = h.run_validation(payload, manifest, gateway=gemini, execute=unavailable, artifacts=artifacts, budget=budget)
    assert run.status == 'failed' and run.mutation is None
    assert budget.used['repairs'] == 0 and budget.used['api_calls'] == 1


def test_failed_gateway_retains_partial_artifacts_without_secret_exception(inputs, artifacts):
    payload, manifest = inputs

    class Broken:
        def generate(self, *args, **kwargs):
            raise RuntimeError('SYNTHETIC_SECRET_SENTINEL')

    with pytest.raises(h.orchestration.PipelineFailure):
        h.run_validation(payload, manifest, gateway=Broken(), execute=SyntheticLoanRuntime(30),
                         artifacts=artifacts, budget=Budget(**h.LIMITS))
    final = json.loads((artifacts.output / 'run-final.json').read_text())
    assert final['status'] == 'failed' and final['evidence'] is None
    assert not any('SYNTHETIC_SECRET_SENTINEL' in p.read_text() for p in artifacts.output.iterdir())


def test_docker_adapter_rejects_batch_before_execution(artifacts):
    sandbox = SimpleNamespace(run_case=lambda *args, **kwargs: pytest.fail('must not launch'))
    execute = h.DockerExecutor(sandbox, artifacts)
    budget = Budget()
    request = ExecuteRequest(language='python', source='pass', test_cases=[h.TestCase(id='a')], mode='batch')
    with pytest.raises(ValueError, match='Batch'):
        execute(request, budget=budget)
    assert budget.used == {}


def test_docker_adapter_reserves_per_case_and_preserves_provenance(artifacts):
    calls = []

    def run_case(language, source, case, *, timeout):
        calls.append(timeout)
        return ExecResult(test_case_id=case.id, status='ok', exit_code=0, execution_mode='mock')

    execute = h.DockerExecutor(SimpleNamespace(run_case=run_case), artifacts)
    request = ExecuteRequest(language='python', source='pass', timeout_seconds=2,
                             test_cases=[h.TestCase(id='a'), h.TestCase(id='b')])
    budget = Budget(max_executions=1)
    with pytest.raises(BudgetExceeded):
        execute(request, budget=budget)
    assert calls == [2] and budget.used['executions'] == 1
    assert json.loads((artifacts.output / artifacts.events[0]['path']).read_text())['result']['execution_mode'] == 'mock'


@pytest.mark.parametrize('failure', [False, True])
def test_usage_proxy_records_only_numeric_provider_counts_and_measured_latency(artifacts, failure):
    def generate_content(**kwargs):
        if failure:
            raise RuntimeError('SYNTHETIC_SECRET_SENTINEL')
        return SimpleNamespace(usage_metadata=SimpleNamespace(total_token_count=123, prompt_token_count=100,
                                                             candidates_token_count='unsafe text'))

    models = h.UsageModels(SimpleNamespace(generate_content=generate_content), artifacts)
    if failure:
        with pytest.raises(RuntimeError):
            models.generate_content()
    else:
        models.generate_content()
    data = json.loads((artifacts.output / artifacts.events[0]['path']).read_text())
    assert data['elapsed_seconds'] >= 0 and 'SYNTHETIC_SECRET_SENTINEL' not in json.dumps(data)
    assert data['usage'] == ({} if failure else {'total_token_count': 123, 'prompt_token_count': 100})


@pytest.mark.parametrize('kind', ['candidate', 'manifest'])
def test_reviewed_input_hash_guard_rejects_tampering(inputs, tmp_path, kind):
    payload, manifest = inputs
    target = tmp_path / '.integration/dataset-df13c35'
    target.mkdir(parents=True)
    encoded = (json.dumps(payload.model_dump(mode='json'), sort_keys=True,
                          ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    if kind == 'candidate':
        payload.python_source = 'print("synthetic")'
        encoded = payload.model_dump_json().encode()
    else:
        manifest['selected_file_sha256']['samples/loan_processing.cob'] = '0' * 64
    (target / 'run_create.json').write_bytes(encoded)
    (target / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='provenance'):
        h.load_inputs(tmp_path)


def test_default_cli_never_initializes_gemini_or_docker(inputs, artifacts, monkeypatch):
    monkeypatch.setattr(h, 'load_inputs', lambda: inputs)
    monkeypatch.setattr(h, 'Artifacts', lambda output: artifacts)
    monkeypatch.setattr(h, 'GoogleGeminiGateway', lambda **kwargs: pytest.fail('live client'))
    monkeypatch.setattr(h, 'check_docker', lambda *args: pytest.fail('docker'))
    assert h.main([]) == 0
    summary = json.loads((artifacts.output / 'summary.json').read_text())
    assert summary['status'] == 'prepared_not_executed' and summary['mode'] == 'prepare'


def test_cli_refuses_artifacts_outside_ignored_directory(tmp_path):
    with pytest.raises(SystemExit) as caught:
        h.main(['--output', str(tmp_path / 'outside')])
    assert caught.value.code == 2 and not (tmp_path / 'outside').exists()


def test_zero_api_replay_preserves_candidate_and_rescores_identical_mutants(inputs, artifacts):
    payload, manifest = inputs
    scripted, execute = h.mock_dependencies(payload)
    modernization = scripted.payloads.popleft()
    candidate = modernization['candidate']
    payload = payload.model_copy(update={'python_source': candidate,
        'business_rules': [{k: v for k, v in r.items() if k not in ('python_first', 'python_last')}
                           | {'candidate_sha256': source_sha256(candidate)} for r in modernization['rules']]})
    gateway = ScriptedGemini([])
    budget = Budget(**(h.LIMITS | {'max_api_calls': 0, 'max_tokens': 0, 'max_repairs': 0}))
    run = h.run_validation(payload, manifest, gateway=gateway, execute=execute,
                           artifacts=artifacts, budget=budget, replay=True)
    assert run.python_source == candidate and not gateway.prompts
    assert budget.used.get('api_calls', 0) == budget.used.get('tokens', 0) == 0
    before = json.loads((artifacts.output / 'mutation-before-strengthening.json').read_text())
    assert [(m['id'], m['source_sha256']) for m in before['mutants']] == [
        (m['id'], m['source_sha256']) for m in run.mutation['mutants']]
    assert run.mutation['killed'] > before['killed']
    assert any(g['accepted'] for g in run.evidence['generated_tests'])


def test_replay_comparison_rejects_changed_mutant_set(artifacts):
    artifacts.json('mutation-before-strengthening.json', {'candidate_sha256': h.RETAINED,
        'mutants': [{'id': 'M-before', 'source_sha256': 'a' * 64}]})
    artifacts.json('mutation-final.json', {'candidate_sha256': h.RETAINED,
        'mutants': [{'id': 'M-after', 'source_sha256': 'a' * 64}]})
    with pytest.raises(ValueError, match='identical candidate and mutant'):
        h.validate_replay_artifacts(artifacts)


def test_original_evidence_directory_hashes_detect_changes(tmp_path):
    original = tmp_path / 'original'
    original.mkdir()
    (original / 'candidate.py').write_text('synthetic source text only')
    before = h.directory_hashes(original)
    assert before == h.directory_hashes(original)
    (original / 'candidate.py').write_text('changed synthetic text')
    assert before != h.directory_hashes(original)
