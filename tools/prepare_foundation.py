"""Materialize allowlisted Git blobs; never checkout, merge, or run fixture code."""
from pathlib import Path
import ast
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BACKEND_COMMIT = "41b831cd691041044ad442172ccb74afc21c4d6c"
LEGACY_COMMIT = "df13c3568b8d4aa5e105557a54b7d99154f57f69"
SCHEMAS = ("backend/app/__init__.py", "backend/app/schemas.py", "backend/app/reports.py")
FIXTURES = ("samples/loan_processing.cob", "samples/business_rules.json",
            "evaluation/initial_tests.json")

# Reviewed additions to the frozen contract, applied to the pinned blob before comparing. Anything
# beyond exactly these is still refused.
AMENDMENTS = {"backend/app/schemas.py": (
    # Phase 2C, approved by Luzain: identity of captured output that is not valid UTF-8.
    (b'    execution_mode: Literal["docker", "mock"] = "docker"  # stamped by the executor\n',
     b'''    execution_mode: Literal["docker", "mock"] = "docker"  # stamped by the executor
    undecoded_sha256: Optional[dict[str, str]] = Field(
        default=None,
        description='SHA-256 of the raw captured bytes of every output that is not valid UTF-8, keyed '
                    '"stdout", "stderr" or "file:<name>". The text fields only approximate those outputs. '
                    '{} means all captured output is valid UTF-8; null means it was not recorded.')
'''),
)}


def compatible_schema(existing: bytes, authoritative: bytes) -> bool:
    """Compare executable ASTs using Python's own source-encoding rules."""
    try:
        return ast.dump(ast.parse(existing), include_attributes=False) == ast.dump(
            ast.parse(authoritative), include_attributes=False)
    except (SyntaxError, UnicodeError, ValueError):
        return False


def prepare(root: Path = ROOT) -> None:
    blobs = []
    for commit, paths in ((BACKEND_COMMIT, SCHEMAS), (LEGACY_COMMIT, FIXTURES)):
        for path in paths:
            target = root / path if path in SCHEMAS else root / ".integration/legacy" / path
            data = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=root,
                                  check=True, capture_output=True).stdout
            pinned = data  # both the pinned contract and its reviewed amendment are acceptable
            for anchor, amended in AMENDMENTS.get(path, ()):
                data = data.replace(anchor, amended, 1)
            if target.exists() and target.read_bytes() not in (pinned, data):
                if path not in SCHEMAS or not any(compatible_schema(target.read_bytes(), v) for v in (pinned, data)):
                    raise RuntimeError(f"Refusing to overwrite semantically differing file: {target}")
            blobs.append((target, data))
    # Check every destination before writing any dependency.
    for target, data in blobs:
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    print("Prepared pinned schemas and three permitted development fixtures.")


if __name__ == "__main__":
    prepare()
