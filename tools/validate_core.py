"""Standalone validation only. Default is offline preparation; --live requires authorization."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tools'))

from app import schemas
from app.schemas import ExecuteRequest, ExecuteResponse, Run, RunCreate, RunResultsUpdate, TestCase
from app.pipeline import orchestration
from app.pipeline.contracts import Budget, ProtocolSpec, RuleContract, source_sha256
from app.pipeline.integration import PipelineService
from app.pipeline.intelligence import GoogleGeminiGateway, suggest_repair
from app.pipeline.review import build_review_report, test_suite_sha256
from app.pipeline.testing import MemoryRunStore, ScriptedGemini
from app.pipeline.verification import compare
from app.reports import ComparisonPolicy

INFRA = '41b831cd691041044ad442172ccb74afc21c4d6c'
DATASET = 'df13c3568b8d4aa5e105557a54b7d99154f57f69'
SOURCE = 'b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013'
SUITE = 'a2e7ab070568491c10fbe7aa3a9300dfd6a21636f521687e38b6438e4df55457'
PAYLOAD = 'ec9e99d8d9b03d19781754c4b2359f06191b169f80c1c810d1551ee059851e5b'
SELECTED_HASHES = {
    'samples/loan_processing.cob': SOURCE,
    'samples/business_rules.json': 'c111e4e80338d7f73ca3eec8eb512f1cc6ba0ff1ad1a0e8cda75f03d92ff3bb2',
    'evaluation/initial_tests.json': 'd88bb06ff1f9448c3b7a638cb2d99f6d0bfd9965b35d3c11e23ead63509f3026',
}
IMAGES = {
    'verishift-cobol:phase8a-41b831c': 'sha256:a980fdb2d5fca33b8e99dca17b018abbdebf7e721483e6ba330d7c436daef246',
    'verishift-python:phase8a-41b831c': 'sha256:b0659d7a8a77c39ea5b5dcf146d9e3e84143b07676b1e7c6f82f85f956b50afc',
}
LIMITS = dict(max_api_calls=3, max_tokens=40000, max_executions=360, max_mutants=6,
              max_proposals=12, max_repairs=1, wall_seconds=900.0, case_timeout=5.0)
RETAINED = '32d10b548efb5a99230bcee0c80197679599080366e4b8903d636bc9b12c3b00'
LIVE_ARTIFACTS = ROOT / '.integration/phase8c/20261213T044039879544Z-live'


def directory_hashes(directory):
    return {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(directory.rglob('*')) if p.is_file()}


def prepare_replay(payload, artifacts, directory=LIVE_ARTIFACTS):
    """Refine mappings automatically; no manually assigned candidate line numbers."""
    from app.pipeline.semantics import refine_mappings
    from app.pipeline.intelligence import validate_candidate
    candidate = (directory / 'candidate.py').read_bytes().decode('utf-8')
    original = (directory / 'original.cob').read_bytes().decode('utf-8')
    initial = [TestCase.model_validate(x) for x in json.loads((directory / 'suite-initial.json').read_text())]
    if (source_sha256(candidate) != RETAINED or source_sha256(original) != SOURCE
            or original != payload.cobol_source or initial != payload.test_cases or test_suite_sha256(initial) != SUITE):
        raise ValueError('Retained candidate/source/initial suite differs from audited evidence')
    validate_candidate(candidate, ProtocolSpec())
    metadata = json.loads((directory / 'business-rules.json').read_text())
    if any(item.get('candidate_sha256') != RETAINED for item in metadata):
        raise ValueError('Retained mappings do not belong to the audited candidate')
    rules = [RuleContract.model_validate({k: v for k, v in item.items() if k != 'candidate_sha256'}) for item in metadata]
    refined = refine_mappings(original, candidate, rules)
    bound = [r.model_dump(mode='json') | {'candidate_sha256': RETAINED} for r in refined]
    artifacts.json('mapping-original.json', metadata)
    artifacts.json('mapping-refined.json', bound)
    artifacts.json('replay-provenance.json', {'retained_directory': str(directory), 'candidate_sha256': RETAINED,
        'mapping_method': 'automatic conservative AST refinement; not manually audited line assignments',
        'candidate_regenerated': False, 'gemini_enabled': False})
    return payload.model_copy(update={'python_source': candidate, 'business_rules': bound})


def validate_replay_artifacts(artifacts):
    def read(name):
        return json.loads((artifacts.output / name).read_text(encoding='utf-8'))
    before, after = read('mutation-before-strengthening.json'), read('mutation-final.json')
    if (before['candidate_sha256'] != RETAINED or after['candidate_sha256'] != RETAINED
            or [(m['id'], m['source_sha256']) for m in before['mutants']]
            != [(m['id'], m['source_sha256']) for m in after['mutants']]):
        raise ValueError('Strengthening comparison requires the identical candidate and mutant sources')
    final = read('verification-final.json')
    accepted = [g for g in read('evidence-final.json')['generated_tests'] if g['accepted']]
    if (not accepted or final['errored'] or final['mismatched'] or after['killed'] <= before['killed']
            or len(read('suite-strengthened.json')) <= 10):
        raise ValueError('Replay did not establish a successful strengthening/rescoring loop')
    result = {'same_mutant_set': True, 'candidate_sha256': RETAINED,
        'before_score': before['score'], 'after_score': after['score'],
        'before_killed': before['killed'], 'after_killed': after['killed'],
        'accepted_test_ids': [g['id'] for g in accepted]}
    artifacts.json('strengthening-comparison.json', result)
    return result


def git(*args, root=ROOT):
    return subprocess.run(['git', *args], cwd=root, check=True, capture_output=True,
                          timeout=15).stdout.decode('utf-8').strip()


def load_inputs(root=ROOT):
    directory = root / '.integration/dataset-df13c35'
    encoded = (directory / 'run_create.json').read_bytes()
    manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
    payload = RunCreate.model_validate_json(encoded)
    if (hashlib.sha256(encoded).hexdigest() != PAYLOAD or manifest['run_create_sha256'] != PAYLOAD
            or manifest['dataset_commit'] != DATASET or manifest['source_sha256'] != SOURCE
            or manifest['selected_file_sha256'] != SELECTED_HASHES
            or manifest['test_suite_sha256'] != SUITE or source_sha256(payload.cobol_source) != SOURCE
            or test_suite_sha256(payload.test_cases) != SUITE or payload.python_source is not None
            or len(payload.test_cases) != 10):
        raise ValueError('Phase 8B input provenance differs from the reviewed payload')
    return payload, manifest


class Artifacts:
    def __init__(self, output):
        self.output = output.resolve()
        self.output.mkdir(parents=True, exist_ok=False)
        self.started = time.monotonic()
        self.events = []

    def json(self, name, value):
        if hasattr(value, 'model_dump'):
            value = value.model_dump(mode='json')
        (self.output / name).write_text(json.dumps(value, indent=2, sort_keys=True) + '\n', encoding='utf-8')

    def text(self, name, value):
        (self.output / name).write_text(value, encoding='utf-8', newline='\n')

    def record(self, kind, value):
        name = f'{len(self.events):04d}-{kind}.json'
        self.json(name, value)
        self.events.append({'kind': kind, 'path': name, 'elapsed_seconds': time.monotonic() - self.started})
        self.json('events.json', self.events)


class LocalRunStore(MemoryRunStore):
    """Validation-only snapshots, never a production database adapter."""
    def __init__(self, run, artifacts):
        super().__init__([run])
        self.artifacts = artifacts
        artifacts.json('run-initial.json', run)

    def update(self, run_id, update):
        run = super().update(run_id, update)
        self.artifacts.record('run-snapshot', run)
        if 'python_source' in update.model_fields_set and run.python_source is not None:
            self.artifacts.text('candidate.py', run.python_source)
        if run.progress:
            print(json.dumps({'progress': run.progress.stage}), flush=True)
        return run


@contextmanager
def observe_stages(artifacts, captured):
    # Scoped to this single-process harness; implementations and return values are unchanged.
    with ExitStack() as stack:
        for name in ('verify', 'mutate', 'strengthen', 'retest_mutations'):
            original = getattr(orchestration, name)

            def observe(*args, _name=name, _original=original, **kwargs):
                result = _original(*args, **kwargs)
                captured.setdefault(_name, []).append(result)
                artifacts.record(_name, result)
                first = {'verify': 'verification-baseline.json', 'mutate': 'mutation-before-strengthening.json'}
                if _name in first and not (artifacts.output / first[_name]).exists():
                    artifacts.json(first[_name], result.report if _name == 'mutate' else result)
                return result

            stack.enter_context(patch.object(orchestration, name, observe))
        yield


class RecordingGateway:
    def __init__(self, delegate, artifacts):
        self.delegate, self.artifacts = delegate, artifacts

    def generate(self, prompt, schema, *, budget, max_tokens):
        result = self.delegate.generate(prompt, schema, budget=budget, max_tokens=max_tokens)
        self.artifacts.record('gemini-' + schema.__name__, result)
        return result


class UsageModels:
    """Only numeric provider usage and measured latency leave the SDK boundary."""
    def __init__(self, models, artifacts):
        self.models, self.artifacts = models, artifacts

    def generate_content(self, **kwargs):
        started = time.monotonic()
        usage = {}
        status = 'failed'
        try:
            response = self.models.generate_content(**kwargs)
            metadata = getattr(response, 'usage_metadata', None)
            for field in ('prompt_token_count', 'candidates_token_count', 'total_token_count',
                          'cached_content_token_count', 'thoughts_token_count'):
                value = getattr(metadata, field, None)
                if type(value) is int and value >= 0:
                    usage[field] = value
            status = 'returned'
            return response
        finally:
            self.artifacts.record('provider-usage', {'status': status, 'usage': usage,
                                  'elapsed_seconds': time.monotonic() - started})


def load_sandbox(worktree):
    if git('rev-parse', 'HEAD', root=worktree) != INFRA:
        raise ValueError('Wrong infrastructure checkout')
    paths = ('backend/app/executor', 'backend/app/config.py', 'backend/app/schemas.py')
    if git('status', '--porcelain', '--untracked-files=all', '--', *paths, root=worktree):
        raise ValueError('Pinned runtime checkout is modified')
    # Relative sandbox imports use authoritative core schemas, not a second public model set.
    namespace = '_verishift_validation_runtime'
    package = ModuleType(namespace)
    package.__path__ = [str(worktree / 'backend/app')]
    sys.modules[namespace] = package
    sys.modules[namespace + '.schemas'] = schemas
    sandbox = importlib.import_module(namespace + '.executor.sandbox')
    if sandbox.DEFAULT_RUNNER is not subprocess.run:
        raise ValueError('Live validation requires the real Docker runner')
    return sandbox


class DockerExecutor:
    def __init__(self, sandbox, artifacts):
        self.sandbox, self.artifacts = sandbox, artifacts

    def __call__(self, request, *, budget):
        if request.mode != 'isolated':
            raise ValueError('Batch execution is disabled for Phase 8C')
        digest = source_sha256(request.source)
        source_dir = self.artifacts.output / 'executed-sources'
        source_dir.mkdir(exist_ok=True)
        source_path = source_dir / (digest + ('.cob' if request.language == 'cobol' else '.py'))
        source_path.write_text(request.source, encoding='utf-8', newline='\n')
        results = []
        for case in request.test_cases:
            budget.reserve(executions=1)
            timeout = min(request.timeout_seconds or budget.case_timeout, budget.timeout())
            result = self.sandbox.run_case(request.language, request.source, case, timeout=timeout)
            results.append(result)
            self.artifacts.record('execution-case', {'language': request.language.value,
                'source_sha256': digest, 'source_path': str(source_path.relative_to(self.artifacts.output)),
                'case': case.model_dump(mode='json'),
                'result': result.model_dump(mode='json'), 'timeout_seconds': timeout})
            budget.remaining_seconds()
        return ExecuteResponse(language=request.language, mode='isolated', results=results)


def docker_command(sandbox, *args):
    return subprocess.run([sandbox.settings.docker_bin, *args], check=True, capture_output=True,
                          timeout=20).stdout.decode('utf-8').strip()


def inventory(sandbox):
    return {'containers': sorted(docker_command(sandbox, 'ps', '-aq', '--filter', 'name=verishift-').splitlines()),
            'tempdirs': sorted(str(p) for p in Path(tempfile.gettempdir()).glob('verishift-*') if p.is_dir())}


def check_docker(worktree, artifacts):
    if sys.platform != 'win32':
        raise ValueError('Phase 8C requires the validated Windows host')
    sandbox = load_sandbox(worktree)
    restrictions = {'memory_limit': '256m', 'cpu_limit': '1', 'pids_limit': 64,
                    'max_output_bytes': 1000000, 'max_output_files': 16,
                    'max_output_files_total_bytes': 4000000, 'kill_timeout_seconds': 10.0,
                    'container_queue_timeout_seconds': 30.0}
    if any(getattr(sandbox.settings, key) != value for key, value in restrictions.items()):
        raise ValueError('Sandbox limits differ from the validated configuration')
    context = docker_command(sandbox, 'context', 'show')
    if context != 'desktop-linux':
        raise ValueError('Use Docker Desktop desktop-linux context')
    metadata = {'infrastructure_commit': INFRA, 'host': 'Windows', 'context': context,
                'server_version': docker_command(sandbox, 'version', '--format', '{{.Server.Version}}'),
                'container_os': docker_command(sandbox, 'info', '--format', '{{.OSType}}'),
                'images': [], 'limits': restrictions, 'batch_enabled': False, 'native_linux_host_validated': False}
    if metadata['container_os'] != 'linux':
        raise ValueError('Linux containers are required')
    for image in (sandbox.settings.cobol_image, sandbox.settings.python_image):
        info = json.loads(docker_command(sandbox, 'image', 'inspect', image, '--format',
                         '{"id":{{json .Id}},"user":{{json .Config.User}},"os":{{json .Os}},"arch":{{json .Architecture}}}'))
        if image not in IMAGES or info['id'] != IMAGES[image] or info['os'] != 'linux':
            raise ValueError('Docker image differs from the validated Phase 8A image')
        metadata['images'].append({'tag': image, **info})
    artifacts.json('docker-provenance.json', metadata)
    before = inventory(sandbox)
    artifacts.json('inventory-before.json', before)
    try:
        execute = DockerExecutor(sandbox, artifacts)
        budget = Budget(max_executions=2, wall_seconds=90, case_timeout=20)
        cobol = (worktree / 'samples/hello.cbl').read_text(encoding='utf-8')
        # Trusted readiness probe, never Gemini-generated code or a reference implementation.
        python = ('import sys, os\nprint("HELLO " + sys.stdin.readline().strip())\n'
                  'print(os.getuid())\nprint(sys.version.split()[0])\nopen("OUT.DAT", "w").write("probe")\n')
        for language, source in (('cobol', cobol), ('python', python)):
            case = TestCase(id='readiness-' + language, stdin='WORLD\n',
                            output_files=['OUT.DAT'] if language == 'python' else [])
            result = execute(ExecuteRequest(language=language, source=source, test_cases=[case]), budget=budget).results[0]
            if result.status != 'ok' or result.truncated or result.execution_mode != 'docker':
                raise RuntimeError('Trusted Docker readiness execution failed')
            if language == 'cobol' and result.stdout.strip() != 'HELLO WORLD':
                raise RuntimeError('COBOL readiness output differs')
            if language == 'python':
                lines = result.stdout.splitlines()
                if len(lines) != 3 or lines[:2] != ['HELLO WORLD', '10001'] or result.output_files != {'OUT.DAT': 'probe'}:
                    raise RuntimeError('Python readiness permissions/output differs')
                metadata['python_container_version'] = lines[2]
        artifacts.json('docker-readiness.json', metadata | {'status': 'passed', 'trusted_cases': 2})
    finally:
        after = inventory(sandbox)
        artifacts.json('inventory-after.json', after)
        leftover = {k: sorted(set(after[k]) - set(before[k])) for k in before}
        artifacts.json('inventory-new-leftovers.json', leftover)
        if any(leftover.values()):
            raise RuntimeError('Docker readiness left new sandbox resources')
    return sandbox


def actionable_discrepancies(report, gaps):
    pairs = []
    # The public report binds case IDs; gap witnesses include proposals not accepted into the suite.
    for comparison in report.verification.cases:
        pairs.append((comparison.test_case_id, comparison.cobol, comparison.python))
    extra_cases = {}
    for gap in gaps:
        extra_cases.update({g.case.id: g.case for g in gap.generated_tests})
        pairs.extend((w.case_id, w.cobol, w.candidate) for w in gap.witnesses)
    complete = []
    for case_id, cobol, candidate in pairs:
        if any(r.status != 'ok' or r.truncated for r in (cobol, candidate)):
            continue
        if compare(cobol, candidate, origin='manual', policy=ComparisonPolicy()).verdict == 'mismatch':
            complete.append({'case_id': case_id, 'cobol': cobol.model_dump(mode='json'),
                             'candidate': candidate.model_dump(mode='json')})
    return complete, extra_cases


def run_validation(payload, manifest, *, gateway, execute, artifacts, budget, replay=False):
    run = Run(id=1, status='pending', created_at=datetime.now(timezone.utc), **payload.model_dump())
    store = LocalRunStore(run, artifacts)
    artifacts.text('original.cob', payload.cobol_source)
    if payload.python_source is not None:
        artifacts.text('candidate.py', payload.python_source)
    artifacts.json('dataset-provenance.json', manifest)
    artifacts.json('suite-initial.json', [c.model_dump(mode='json') for c in payload.test_cases])
    artifacts.json('budget-configured.json', {key: getattr(budget, key) for key in LIMITS})
    captured, history = {}, []
    # One bounded experiment shares counters across initial execution and explicit repairs.
    service = PipelineService(store=store, gemini=RecordingGateway(gateway, artifacts), execute=execute,
                              budget_factory=lambda: budget)
    try:
        with observe_stages(artifacts, captured):
            report = service.reverify_candidate(1) if replay else service.initial_modernization(1)
            while True:
                current = store.get(1)
                discrepancies, extra_cases = actionable_discrepancies(report, captured.get('strengthen', []))
                known_cases = {case.id: case for case in current.test_cases or []} | extra_cases
                for discrepancy in discrepancies:
                    discrepancy['case'] = known_cases[discrepancy['case_id']].model_dump(mode='json')
                artifacts.json('unresolved-discrepancies.json', discrepancies)
                if (current.status == 'failed' or report.verification.errored or not discrepancies
                        or budget.used.get('repairs', 0) >= budget.max_repairs):
                    break
                artifacts.record('repair-discrepancies', discrepancies)
                rules = orchestration._rules(current.business_rules, current.cobol_source, current.python_source)
                suggestion = suggest_repair(current.cobol_source, current.python_source,
                    {'actual_discrepancies': discrepancies}, ProtocolSpec(), rules,
                    gemini=service.gemini, budget=budget)
                cases = {case.id: case for case in current.test_cases}
                for discrepancy in discrepancies:
                    identifier = discrepancy['case_id']
                    if identifier in extra_cases:
                        cases[identifier] = extra_cases[identifier]
                history.append({'before_sha256': source_sha256(current.python_source),
                                'after_sha256': source_sha256(suggestion.candidate),
                                'reason': suggestion.reason, 'uncertainties': list(suggestion.uncertainties)})
                artifacts.json('repair-history.json', history)
                # RepairSuggestion supplies no new mappings. Invalidate them and previous evidence explicitly.
                metadata = [dict(r, python_lines=[], candidate_sha256=None) for r in current.business_rules or []]
                store.update(1, RunResultsUpdate(python_source=suggestion.candidate, business_rules=metadata,
                    test_cases=list(cases.values()), verification=None, mutation=None, evidence=None))
                captured.clear()
                previously_matching = {c.test_case_id for c in report.verification.cases if c.verdict == 'match'}
                rejected = None
                regressed = []
                try:
                    trial = service.reverify_candidate(1)
                    matching = {c.test_case_id for c in trial.verification.cases if c.verdict == 'match'}
                    regressed = sorted(previously_matching - matching)
                    if regressed or trial.verification.errored or store.get(1).status == 'failed':
                        rejected = 'Repair regressed prior matches or could not be completely verified.'
                except orchestration.PipelineConflict:
                    raise  # Never restore over an external candidate/source/input edit.
                except Exception as error:
                    rejected = f'Repair verification stopped ({type(error).__name__}).'
                if rejected:
                    history[-1].update(accepted=False, rejection=rejected, regressed_case_ids=regressed)
                    artifacts.record('repair-rejected', {'reason': rejected, 'regressed_case_ids': regressed,
                                                        'trial_run': store.get(1).model_dump(mode='json')})
                    restored = current.model_dump(mode='json')
                    keys = ('python_source', 'business_rules', 'test_cases', 'unsupported_constructs',
                            'verification', 'mutation', 'evidence', 'status', 'progress')
                    store.update(1, RunResultsUpdate(**{key: restored[key] for key in keys}))
                    break
                history[-1]['accepted'] = True
                report = trial
        return store.get(1)
    finally:
        current = store.get(1)
        artifacts.json('run-final.json', current)
        artifacts.json('suite-strengthened.json', [c.model_dump(mode='json') for c in current.test_cases or []])
        artifacts.json('business-rules.json', current.business_rules)
        artifacts.json('verification-final.json', current.verification)
        artifacts.json('mutation-final.json', current.mutation)
        artifacts.json('evidence-final.json', current.evidence)
        artifacts.json('source-and-suite-hashes.json', {
            'original_cobol_sha256': source_sha256(current.cobol_source),
            'candidate_sha256': source_sha256(current.python_source) if current.python_source is not None else None,
            'initial_suite_sha256': test_suite_sha256(payload.test_cases),
            'final_suite_sha256': test_suite_sha256(current.test_cases or []),
        })
        artifacts.json('repair-history.json', history)
        artifacts.json('review.json', build_review_report(current))
        artifacts.json('budget-consumed.json', budget.used)


def mock_dependencies(payload):
    # Reuse the existing deterministic AST-only fixture; no candidate program is executed.
    sys.path.insert(0, str(ROOT / 'backend/tests/pipeline'))
    from test_core_integration import SyntheticLoanRuntime, candidate_source
    rule = RuleContract(id='R-004', name='MOCK overdue fee', description='Synthetic mock fixture only',
                        cobol_lines=(113, 120), python_lines=(4,), condition='days > 30', expected_behavior='500 fee')
    line = candidate_source(30).splitlines()[3]
    gemini = ScriptedGemini([{'explanation': 'MOCK: not Gemini or COBOL evidence', 'candidate': candidate_source(30),
                             'rules': [rule.model_dump(mode='json') | {'python_first': line, 'python_last': line}]}])
    return gemini, SyntheticLoanRuntime(30)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    for mode in ('mock', 'docker-check', 'live', 'replay'):
        modes.add_argument('--' + mode, action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--worktree', type=Path, default=ROOT / '.integration/sandbox-41b831c')
    args = parser.parse_args(argv)
    mode = 'replay' if args.replay else 'live' if args.live else 'mock' if args.mock else 'docker-check' if args.docker_check else 'prepare'
    base = (ROOT / '.integration/phase8c').resolve()
    output = args.output or base / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + mode)
    if not output.resolve().is_relative_to(base):
        parser.error('Artifacts must remain under ignored .integration/phase8c')
    protected = (LIVE_ARTIFACTS.resolve(), (ROOT / '.integration/phase8c/20261213T050215708265Z-replay').resolve())
    if any(output.resolve().is_relative_to(directory) for directory in protected):
        parser.error('Output cannot be nested inside preserved historical evidence')
    artifacts = Artifacts(output)
    gateway = sandbox = before = budget = original_hashes = None
    summary = {'mode': mode, 'status': 'failed', 'artifact_directory': str(artifacts.output),
               'behavioral_equivalence_proven': False}
    try:
        payload, manifest = load_inputs()
        if mode == 'replay':
            original_hashes = directory_hashes(LIVE_ARTIFACTS)
            artifacts.json('original-live-artifacts-before.json', original_hashes)
            payload = prepare_replay(payload, artifacts)
        artifacts.json('core-provenance.json', {'head': git('rev-parse', 'HEAD'),
            'dirty_paths': git('status', '--porcelain', '--untracked-files=all', '--', 'tools', 'backend', 'docs').splitlines(),
            'python_version': sys.version.split()[0], 'dataset_commit': DATASET, 'infrastructure_commit': INFRA})
        if mode in ('live', 'docker-check', 'replay'):
            sandbox = check_docker(args.worktree.resolve(), artifacts)
        if mode in ('live', 'mock', 'replay'):
            limits = LIMITS | dict(max_api_calls=0, max_tokens=0, max_repairs=0) if mode == 'replay' else LIMITS
            budget = Budget(**limits)
            if mode == 'live':
                gateway = GoogleGeminiGateway(attempts=1, request_seconds=45, cache_size=32)
                # At most three total uncached calls and 40K reserved tokens: below this model's
                # reported 15 RPM/250K TPM; no model switch or hidden SDK retry is enabled.
                original_client = gateway.client
                gateway.client = SimpleNamespace(models=UsageModels(original_client.models, artifacts))
                execute = DockerExecutor(sandbox, artifacts)
                before = inventory(sandbox)
                artifacts.json('live-inventory-before.json', before)
                artifacts.json('gemini-configured.json', {'model': gateway.model, 'attempts': 1,
                               'request_seconds': 45, 'max_total_calls': LIMITS['max_api_calls']})
            elif mode == 'replay':
                gateway, execute = ScriptedGemini([]), DockerExecutor(sandbox, artifacts)
                before = inventory(sandbox)
                artifacts.json('live-inventory-before.json', before)
            else:
                gateway, execute = mock_dependencies(payload)
            run = run_validation(payload, manifest, gateway=gateway, execute=execute, artifacts=artifacts,
                                 budget=budget, replay=mode == 'replay')
            summary.update(run_status=run.status.value, execution_mode=run.evidence['execution_mode'] if run.evidence else None)
            review = build_review_report(run)
            summary['status'] = 'completed_for_review' if run.status == 'completed' and not review['issues'] else 'incomplete'
            if run.verification:
                summary['verification'] = {key: run.verification[key] for key in ('total', 'matched', 'mismatched', 'errored')}
                if run.verification['mismatched']:
                    summary['status'] = 'candidate_discrepancy'
            if run.mutation:
                summary['mutation'] = {key: run.mutation[key] for key in ('total', 'killed', 'survived', 'timeout', 'invalid')}
            unresolved = json.loads((artifacts.output / 'unresolved-discrepancies.json').read_text(encoding='utf-8'))
            summary['unresolved_actual_discrepancies'] = len(unresolved)
            if unresolved:
                summary['status'] = 'candidate_discrepancy'
            if mode == 'replay':
                summary['strengthening'] = validate_replay_artifacts(artifacts)
        else:
            summary['status'] = 'docker_ready' if mode == 'docker-check' else 'prepared_not_executed'
    except Exception as error:
        summary.update(status='failed', error_type=type(error).__name__)
    finally:
        if original_hashes is not None:
            preserved = directory_hashes(LIVE_ARTIFACTS) == original_hashes
            summary['original_live_artifacts_unchanged'] = preserved
            artifacts.json('original-live-artifacts-preserved.json', {'unchanged': preserved})
            if not preserved:
                summary['status'] = 'original_artifacts_changed'
        if mode == 'live' and gateway is not None:
            try:
                original_client.close()
            except Exception:
                summary['client_cleanup_error'] = True
        if before is not None:
            try:
                after = inventory(sandbox)
                artifacts.json('live-inventory-after.json', after)
                leftovers = {k: sorted(set(after[k]) - set(before[k])) for k in before}
                artifacts.json('live-inventory-new-leftovers.json', leftovers)
                if any(leftovers.values()):
                    summary['status'] = 'cleanup_failed'
            except Exception as error:
                summary.update(status='cleanup_unverified', cleanup_error_type=type(error).__name__)
        summary['measured_elapsed_seconds'] = time.monotonic() - artifacts.started
        if budget is not None:
            summary['measured_pipeline_seconds'] = budget.clock() - budget._started
        usage = [json.loads((artifacts.output / e['path']).read_text(encoding='utf-8'))
                 for e in artifacts.events if e['kind'] == 'provider-usage']
        summary['provider_api_attempts'] = len(usage)
        summary['provider_usage_complete'] = bool(usage) and all('total_token_count' in e['usage'] for e in usage)
        summary['provider_total_tokens'] = (sum(e['usage']['total_token_count'] for e in usage)
                                            if summary['provider_usage_complete'] else None)
        if budget is not None:
            summary['budget_used'] = budget.used
        artifacts.json('summary.json', summary)
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary['status'] in {'completed_for_review', 'docker_ready', 'prepared_not_executed'} else 1


if __name__ == '__main__':
    raise SystemExit(main())
