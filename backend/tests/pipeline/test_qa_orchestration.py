"""Final QA reproductions: mutable inputs, review bindings and repair regressions."""
import importlib.util
import json
from pathlib import Path

import pytest

from app.pipeline.contracts import Budget, source_sha256
from app.pipeline.orchestration import PipelineConflict, run_pipeline
from app.pipeline.review import build_review_report
from app.pipeline.testing import ScriptedGemini
from test_core_integration import SyntheticLoanRuntime, candidate_source, quoted
from test_orchestration import setup_run, run_complete

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location('qa_harness', ROOT / 'tools/validate_core.py')
h = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(h)


def test_concurrent_input_edit_is_not_overwritten_by_pipeline_results():
    store, _ = setup_run(candidate=candidate_source(30))
    runtime = SyntheticLoanRuntime(30)
    edited = 'L001|999.00|5.00|10\nEND\n'

    def executor(request, *, budget):
        response = runtime(request, budget=budget)
        store.runs[1].test_cases[0].stdin = edited
        return response

    with pytest.raises(PipelineConflict, match='suite|input'):
        run_pipeline(1, store=store, gemini=ScriptedGemini([]), execute=executor, budget=Budget())
    assert store.get(1).test_cases[0].stdin == edited
    assert store.get(1).evidence is None


def test_review_rejects_accepted_case_with_same_id_but_changed_input():
    store, _, _ = run_complete()
    run = store.get(1)
    generated = next(g for g in run.evidence['generated_tests'] if g['accepted'])
    generated['case']['stdin'] = 'L001|999.00|5.00|30\nEND\n'
    review = build_review_report(run)
    assert not review['ready_for_human_review']
    assert any('generated' in issue.lower() for issue in review['issues'])


@pytest.mark.parametrize('claim', ['missing_target', 'unsupported_kill'])
def test_review_rejects_generated_target_claim_not_supported_by_final_mutation_evidence(claim):
    store, _, _ = run_complete()
    run = store.get(1)
    generated = next(g for g in run.evidence['generated_tests'] if g['accepted'])
    if claim == 'missing_target':
        generated['target_mutant_ids'] = ['M-synthetic-absent']
    else:
        target = next(m for m in run.evidence['mutation']['mutants'] if generated['id'] not in m['killed_by'])
        generated['target_mutant_ids'] = [target['id']]
    assert not build_review_report(run)['ready_for_human_review']


def test_regressing_repair_restores_prior_candidate_and_evidence(tmp_path):
    from prepare_dataset import prepare_dataset
    root = tmp_path / 'inputs'
    prepare_dataset(output=root / '.integration/dataset-df13c35')
    payload, manifest = h.load_inputs(root)
    script, execute = h.mock_dependencies(payload)
    modern = script.payloads.popleft()
    modern['candidate'] = candidate_source(70)
    modern['rules'] = [quoted(r, modern['candidate']) for r in modern['rules']]
    # Fixes previously failing overdue cases, but regresses all previously matching short-overdue cases.
    gemini = ScriptedGemini([modern, {'candidate': candidate_source(0), 'reason': 'Synthetic regressing repair'}])
    artifacts = h.Artifacts(tmp_path / 'artifacts')
    run = h.run_validation(payload, manifest, gateway=gemini, execute=execute, artifacts=artifacts,
                           budget=Budget(**h.LIMITS))
    assert run.python_source == candidate_source(70)
    assert run.evidence['candidate_sha256'] == source_sha256(candidate_source(70))
    assert len(run.test_cases) == 10
    history = json.loads((artifacts.output / 'repair-history.json').read_text())
    assert history[0]['accepted'] is False
    assert history[0]['regressed_case_ids']
    assert any(event['kind'] == 'repair-rejected' for event in artifacts.events)


def test_replay_validation_failure_cannot_leave_successful_cli_status(tmp_path, monkeypatch):
    from prepare_dataset import prepare_dataset
    root = tmp_path / 'inputs'
    prepare_dataset(output=root / '.integration/dataset-df13c35')
    inputs = h.load_inputs(root)
    store, _, _ = run_complete()
    artifacts = h.Artifacts(tmp_path / 'artifacts')
    monkeypatch.setattr(h, 'Artifacts', lambda output: artifacts)
    monkeypatch.setattr(h, 'load_inputs', lambda: inputs)
    monkeypatch.setattr(h, 'prepare_replay', lambda payload, *args: payload)
    monkeypatch.setattr(h, 'directory_hashes', lambda path: {'synthetic': 'unchanged'})
    monkeypatch.setattr(h, 'check_docker', lambda *args: object())
    monkeypatch.setattr(h, 'inventory', lambda *args: {'containers': [], 'tempdirs': []})

    def run(*args, **kwargs):
        artifacts.json('unresolved-discrepancies.json', [])
        return store.get(1)

    monkeypatch.setattr(h, 'run_validation', run)
    def invalid(*args):
        raise ValueError('Synthetic mismatch in same-mutant-set validation')
    monkeypatch.setattr(h, 'validate_replay_artifacts', invalid)
    assert h.main(['--replay']) == 1
    assert json.loads((artifacts.output / 'summary.json').read_text())['status'] == 'failed'


def test_cli_refuses_nested_output_inside_preserved_evidence_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(h, 'ROOT', tmp_path)
    protected = tmp_path / '.integration/phase8c/synthetic-protected'
    protected.mkdir(parents=True)
    monkeypatch.setattr(h, 'LIVE_ARTIFACTS', protected)
    destination = protected / 'qa-must-not-create'
    assert not destination.exists()
    with pytest.raises(SystemExit) as caught:
        h.main(['--output', str(destination)])
    assert caught.value.code == 2 and not destination.exists()


def test_renewed_mapping_assessment_replaces_stale_automatic_limitation():
    from app.pipeline.contracts import RuleContract
    from app.pipeline.semantics import refine_mappings
    from test_semantics import program
    rule = RuleContract(id='interest', description='Interest calculation', cobol_lines=(1,), python_lines=(1,),
                        condition='Positive balance', expected_behavior='Multiply balance and rate divided by100')
    unverified = refine_mappings('* source', 'pass\n', [rule])[0]
    assert any('unavailable or ambiguous' in n for n in unverified.uncertainties)
    verified = refine_mappings('* source', program(), [unverified])[0]
    assert not any('unavailable or ambiguous' in n for n in verified.uncertainties)
