"""Materialize allowlisted Git blobs; never checkout, merge, or run fixture code."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BACKEND_COMMIT = "9d433f32ce60ae06fc10787b52a420db71a847e4"
LEGACY_COMMIT = "d96f87ad33a9590a14b82b5fed1a5a0818305e18"
SCHEMAS = ("backend/app/__init__.py", "backend/app/schemas.py", "backend/app/reports.py")
FIXTURES = ("samples/loan_processing.cob", "samples/business_rules.json",
            "evaluation/initial_tests.json")


def prepare(root: Path = ROOT) -> None:
    blobs = []
    for commit, paths in ((BACKEND_COMMIT, SCHEMAS), (LEGACY_COMMIT, FIXTURES)):
        for path in paths:
            target = root / path if path in SCHEMAS else root / ".integration/legacy" / path
            data = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=root,
                                  check=True, capture_output=True).stdout
            if target.exists() and target.read_bytes() != data:
                raise RuntimeError(f"Refusing to overwrite differing file: {target}")
            blobs.append((target, data))
    # Check every destination before writing any dependency.
    for target, data in blobs:
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    print("Prepared pinned schemas and three permitted development fixtures.")


if __name__ == "__main__":
    prepare()
