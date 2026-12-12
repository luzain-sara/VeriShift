"""Initialize only allowlisted development dependencies before core test collection."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def pytest_configure(config):
    # A fresh checkout has neither ignored fixtures nor the temporary-directory parent.
    (ROOT / '.integration').mkdir(exist_ok=True)
    spec = importlib.util.spec_from_file_location('verishift_prepare_tests', ROOT / 'tools/prepare_foundation.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.prepare(ROOT)
