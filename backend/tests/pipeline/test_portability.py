"""Portability and authoritative-schema compatibility regressions; no credentials read."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]


def loader():
    spec = importlib.util.spec_from_file_location('foundation_under_test', ROOT / 'tools/prepare_foundation.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_schema_comparison_accepts_comments_and_line_endings_without_overwrite():
    compare = loader().compatible_schema
    assert compare(b'class Rule:\r\n    value: int = 1 # comment\r\n', b'class Rule:\n    value: int = 1\n')


@pytest.mark.parametrize('changed', [
    'class Rule:\n    value: int = 2\n',
    'class Rule:\n    value: str = 1\n',
    'class Rule:\n    value: int = Field(ge=0)\n',
    'class Rule:\n    value: int = 1\n    extra: str\n',
    'class Rule:\n    value: int = 1\n    def validate(self): return False\n',
    'not valid python !',
])
def test_semantic_changes_are_never_silently_accepted(changed):
    assert not loader().compatible_schema(changed.encode(), b'class Rule:\n    value: int = 1\n')


def test_prepare_preserves_compatible_existing_authoritative_file(tmp_path, monkeypatch):
    from types import SimpleNamespace
    module = loader()
    def source(args, **kwargs):
        path = args[-1].split(':', 1)[1]
        data = b'class Rule:\n    value: int = 1\n' if path in module.SCHEMAS else b'trusted development fixture\n'
        return SimpleNamespace(stdout=data)
    monkeypatch.setattr(module.subprocess, 'run', source)
    existing = tmp_path / 'backend/app/schemas.py'
    existing.parent.mkdir(parents=True)
    original = b'class Rule:\r\n    value: int = 1 # authoritative comment\r\n'
    existing.write_bytes(original)
    module.prepare(tmp_path)
    assert existing.read_bytes() == original
    existing.write_text('class Rule:\n    value: int = 99\n')
    with pytest.raises(RuntimeError, match='semantically differing'):
        module.prepare(tmp_path)


def test_only_the_reviewed_amendment_to_the_frozen_contract_is_accepted():
    module = loader()
    path = 'backend/app/schemas.py'
    pinned = subprocess.run(['git', 'show', f'{module.BACKEND_COMMIT}:{path}'], cwd=ROOT, check=True,
                            capture_output=True).stdout
    amended = pinned
    for anchor, replacement in module.AMENDMENTS[path]:
        assert amended.count(anchor) == 1
        amended = amended.replace(anchor, replacement)
    current = (ROOT / path).read_bytes()
    assert module.compatible_schema(current, amended) and not module.compatible_schema(current, pinned)
    # a partial or altered version of the newest amendment is not one of the reviewed states
    partial = current.replace(b'    runtime_version: Optional[str]', b'    runtime_version: str', 1)
    assert partial != current and not module.compatible_schema(partial, amended)
    widened = current.replace(b'class ExecResult(BaseModel):', b'class ExecResult(BaseModel):\n    extra: int = 0', 1)
    assert widened != current and not module.compatible_schema(widened, amended)


@pytest.mark.parametrize('path, ignored', [
    ('backend/app/__init__.py', False), ('backend/app/schemas.py', False), ('backend/app/reports.py', False),
    ('.env', True), ('.env.local', True), ('.env.example', False),
])
def test_git_ignore_tracks_authority_and_excludes_credentials(path, ignored):
    result = subprocess.run(['git', 'check-ignore', '--no-index', '-q', '--', path], cwd=ROOT)
    assert result.returncode == (0 if ignored else 1)


def test_fresh_checkout_initializes_dependencies_and_tmp_parent(tmp_path):
    fresh = tmp_path / 'fresh'
    subprocess.run(['git', 'clone', '--shared', '--quiet', str(ROOT), str(fresh)], check=True, capture_output=True)
    for name in ['.gitignore', 'pytest.ini', 'tools/prepare_foundation.py', 'backend/tests/pipeline/conftest.py']:
        target = fresh / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    assert not (fresh / '.integration').exists()
    probe = fresh / 'backend/tests/pipeline/test_fresh_probe.py'
    probe.write_text('''from pathlib import Path
from app.schemas import TestCase
from app.pipeline.contracts import Budget

def test_fresh(tmp_path):
    root = Path(__file__).resolve().parents[3]
    assert (root / '.integration/legacy/evaluation/initial_tests.json').is_file()
    assert (root / 'backend/app/reports.py').is_file()
    assert tmp_path.is_dir()
    assert TestCase(id='T').stdin == ''
    assert Budget().timeout() > 0
''', encoding='utf-8')
    env = {key: os.environ[key] for key in ('SystemRoot','PATH','PATHEXT','TEMP','TMP','USERPROFILE','LOCALAPPDATA') if key in os.environ}
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q', str(probe), '--basetemp', str(fresh / '.integration/pytest-tmp')],
                            cwd=fresh, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '1 passed' in result.stdout

@pytest.mark.parametrize('name, old, new', [
    ('schemas.py', b'max_length=500_000', b'max_length=500_001'),
    ('reports.py', b'denom = self.total - self.invalid', b'denom = self.total'),
])
def test_real_authoritative_constraints_and_validator_bodies_are_preserved(name, old, new):
    source = (ROOT / 'backend/app' / name).read_bytes()
    assert old in source
    assert loader().compatible_schema(source, b'# formatting-only annotation\n' + source)
    assert not loader().compatible_schema(source, source.replace(old, new, 1))


def test_source_encoding_cannot_hide_a_changed_literal():
    source = "label = 'caf\u00e9'\n".encode('utf-8')
    assert loader().compatible_schema(b'\xef\xbb\xbf' + source, source)
    assert not loader().compatible_schema(b'# coding: latin-1\n' + source, source)
