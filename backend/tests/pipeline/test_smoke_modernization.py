"""Offline testing of the explicit live gate; no API key is inspected or real SDK constructed."""
import importlib.util
from pathlib import Path
import json

from app.pipeline.testing import ScriptedGemini
from test_core_integration import candidate_source

ROOT = Path(__file__).resolve().parents[3]


def smoke_module():
    spec = importlib.util.spec_from_file_location('smoke_modernization', ROOT / 'tools/smoke_modernization.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_preparation_does_not_construct_live_client_or_read_env_file(monkeypatch):
    module = smoke_module()
    read_text = Path.read_text
    def guarded(path, *args, **kwargs):
        assert path.name != '.env'
        return read_text(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', guarded)
    def forbidden(**kwargs):
        raise AssertionError('SDK must not be constructed during preparation')
    result = module.run_smoke(gateway_factory=forbidden)
    assert result['status'] == 'prepared_not_executed'
    assert result['max_api_calls'] == 1 and result['max_tokens'] == 16000
    assert result['runtime_execution'] == 'not_run' and result['rule_context_count'] == 6


def test_live_branch_calls_actual_modernize_with_injected_double_only():
    module = smoke_module()
    closed, options = [], []
    gateway = ScriptedGemini([{'explanation': 'Synthetic response, not live Gemini.',
        'candidate': candidate_source(30),
        'rules': [{'id': 'R1', 'description': 'Synthetic rule', 'cobol_lines': [1], 'python_lines': [4],
                   'python_first': candidate_source(30).splitlines()[3], 'python_last': candidate_source(30).splitlines()[3],
                   'condition': 'days', 'expected_behavior': 'fee'}]}])
    gateway.close = lambda: closed.append(True)
    def factory(**kwargs):
        options.append(kwargs)
        return gateway
    result = module.run_smoke(live=True, gateway_factory=factory)
    assert result['status'] == 'structured_modernization_validated'
    assert result['budget_used']['api_calls'] == 1 and result['budget_used']['tokens'] == 16000
    assert result['runtime_execution'] == 'not_run' and result['rule_count'] == 1
    assert closed == [True] and options[0]['attempts'] == 1 and options[0]['cache_size'] > 0
    assert 'candidate' not in result


def test_smoke_failure_never_echoes_provider_exception_text():
    module = smoke_module()
    def broken(**kwargs):
        raise RuntimeError('SYNTHETIC_SECRET_SENTINEL')
    result = module.run_smoke(live=True, gateway_factory=broken)
    assert result['status'] == 'failed'
    assert 'SYNTHETIC_SECRET_SENTINEL' not in json.dumps(result)


def test_cli_is_offline_by_default(monkeypatch, capsys):
    module = smoke_module()
    called = []
    def fake(**kwargs):
        called.append(kwargs)
        return {'status': 'prepared_not_executed'}
    monkeypatch.setattr(module, 'run_smoke', fake)
    assert module.main([]) == 0 and called == [{'live': False}]
    assert json.loads(capsys.readouterr().out)['status'] == 'prepared_not_executed'
