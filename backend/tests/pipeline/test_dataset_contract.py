"""Pinned initial dataset only: no reference/evaluation execution or oracle outputs."""
from copy import deepcopy
from decimal import Decimal
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from app.pipeline.adapters import parse_record, serialize_records
from app.pipeline.review import test_suite_sha256 as suite_sha256
from app.schemas import RunCreate, TestCase

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location('prepare_dataset', ROOT / 'tools/prepare_dataset.py')
dataset = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dataset)
HASHES = {
    'samples/loan_processing.cob': 'b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013',
    'samples/business_rules.json': 'c111e4e80338d7f73ca3eec8eb512f1cc6ba0ff1ad1a0e8cda75f03d92ff3bb2',
    'evaluation/initial_tests.json': 'd88bb06ff1f9448c3b7a638cb2d99f6d0bfd9965b35d3c11e23ead63509f3026',
}


@pytest.fixture
def blobs():
    return {path: (ROOT / '.integration/legacy' / path).read_bytes() for path in HASHES}


def test_pinned_dataset_schema_and_exact_stdin(blobs):
    assert {path: hashlib.sha256(data).hexdigest() for path, data in blobs.items()} == HASHES
    raw = json.loads(blobs['evaluation/initial_tests.json'])
    assert set(raw) == {'suite_name', 'description', 'tests'}
    payload = dataset.build_run_create(blobs)
    assert len(payload.test_cases) == 10
    assert [case.id for case in payload.test_cases] == [f'T-{n:03d}' for n in range(1, 11)]
    for row, case in zip(raw['tests'], payload.test_cases, strict=True):
        assert set(row) == {'test_id', 'input', 'rule_ids', 'origin'}
        assert type(case) is TestCase and case.origin == 'initial'
        assert case.stdin == row['input'] + '\nEND\n'
        assert case.stdin.splitlines().count('END') == 1
        assert case.rule_ids == row['rule_ids']
        assert not case.files and not case.output_files
        record = parse_record(row['input'])
        assert isinstance(record.balance, Decimal) and isinstance(record.rate, Decimal)
        # Conservative upper bound, not an invented expected runtime output.
        assert record.balance * 2 + 500 <= Decimal('999999999.99')
    assert payload.python_source is None and payload.unsupported_constructs is None
    assert suite_sha256(payload.test_cases) == 'a2e7ab070568491c10fbe7aa3a9300dfd6a21636f521687e38b6438e4df55457'


def test_six_source_linked_rules(blobs):
    payload = dataset.build_run_create(blobs)
    expected = [[48, 60, 62, 78], [80, 96], [113, 116], [113, 120],
                [109, 111, 122, 123], [33, 41, 43, 44, 106]]
    assert len(payload.cobol_source.splitlines()) == 136
    assert [r['id'] for r in payload.business_rules] == [f'R-{n:03d}' for n in range(1, 7)]
    assert [r['cobol_lines'] for r in payload.business_rules] == expected
    assert all(not r['python_lines'] for r in payload.business_rules)


def test_reproducible_artifacts_and_three_file_git_allowlist(tmp_path, monkeypatch):
    calls = []
    original = dataset.subprocess.run

    def capture(command, **kwargs):
        calls.append(command)
        return original(command, **kwargs)

    monkeypatch.setattr(dataset.subprocess, 'run', capture)
    manifest = dataset.prepare_dataset(output=tmp_path)
    encoded = (tmp_path / 'run_create.json').read_bytes()
    parsed = RunCreate.model_validate_json(encoded)
    assert parsed.python_source is None and len(parsed.test_cases) == 10
    assert manifest['selected_file_sha256'] == HASHES
    assert manifest['run_create_sha256'] == hashlib.sha256(encoded).hexdigest()
    assert manifest['test_suite_sha256'] == suite_sha256(parsed.test_cases)
    assert manifest['member2_reference_validation_reported']['independently_reproduced'] is False
    assert calls == [['git', 'rev-parse', dataset.LEGACY_COMMIT + '^{commit}']] + [
        ['git', 'show', dataset.LEGACY_COMMIT + ':' + path] for path in dataset.SELECTED]
    assert dataset.prepare_dataset(output=tmp_path) == manifest
    assert (tmp_path / 'run_create.json').read_bytes() == encoded


@pytest.mark.parametrize('change', ['missing_file', 'extra_file', 'missing_rule', 'unknown_rule',
                                 'unknown_annotation', 'bad_source', 'duplicate_id', 'preterminated'])
def test_invalid_preparation_rejected(blobs, change):
    rules = json.loads(blobs['samples/business_rules.json'])
    tests = json.loads(blobs['evaluation/initial_tests.json'])
    if change == 'missing_file':
        blobs.pop('samples/loan_processing.cob')
    elif change == 'extra_file':
        blobs['unexpected.txt'] = b'unused synthetic file'
    elif change == 'missing_rule':
        rules['rules'].pop()
    elif change == 'unknown_rule':
        rules['rules'][0]['rule_id'] = 'R-999'
    elif change == 'unknown_annotation':
        tests['tests'][0]['rule_ids'] = ['R-999']
    elif change == 'bad_source':
        rules['rules'][0]['source_lines'] = [137]
    elif change == 'duplicate_id':
        tests['tests'].append(deepcopy(tests['tests'][0]))
    elif change == 'preterminated':
        tests['tests'][0]['input'] += '\nEND\n'
    if 'samples/business_rules.json' in blobs:
        blobs['samples/business_rules.json'] = json.dumps(rules).encode()
    if 'evaluation/initial_tests.json' in blobs:
        blobs['evaluation/initial_tests.json'] = json.dumps(tests).encode()
    with pytest.raises(ValueError):
        dataset.build_run_create(blobs)


def test_existing_serializer_supports_multi_record_testcase(blobs):
    rows = json.loads(blobs['evaluation/initial_tests.json'])['tests'][:2]
    stdin = serialize_records([parse_record(row['input']) for row in rows])
    case = TestCase(id='synthetic-batch', origin='manual', stdin=stdin)
    assert case.stdin == '\n'.join([row['input'] for row in rows] + ['END', ''])
    assert case.stdin.splitlines().count('END') == 1


def test_confirmed_domain_is_broader_than_frozen_adapter():
    # Valid Member 2 business-domain input with zero interest/penalty; currently unsupported.
    # This is a compatibility gap, not an invalid-record rejection case in the initial suite.
    with pytest.raises(ValueError):
        parse_record('L001|999999999.99|0.00|0')
