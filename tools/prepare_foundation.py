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
    # Phase 2F, approved by Luzain: where and how a result was produced.
    (b"""                    '{} means all captured output is valid UTF-8; null means it was not recorded.')\n""",
     b"""                    '{} means all captured output is valid UTF-8; null means it was not recorded.')
    image_id: Optional[str] = Field(
        default=None,
        description='Immutable ID (sha256:...) of the image the program was run in. null: not recorded.')
    runtime_version: Optional[str] = Field(
        default=None,
        description='Compiler (COBOL) or interpreter (Python) version reported by that image itself, read '
                    'without any program present. null: not recorded.')
    attempts: Optional[int] = Field(
        default=None, ge=0,
        description='Containers tried for this result, counting a shared compile: 0 none, 1 first attempt, '
                    '2 retried after an infrastructure failure before the program started. null: not recorded.')
"""),
),
"backend/app/reports.py": (
    # Phase 5, approved by Luzain: the unavailable verdict and mutation completeness.
    (b'    verdict: Literal["match", "mismatch", "cobol_error", "python_error", "infra_error", "truncated"]\n',
     b'    # unavailable: the text matches, but it lost bytes that were never recorded, so equality is unknown\n    verdict: Literal["match", "mismatch", "cobol_error", "python_error", "infra_error", "truncated", "unavailable"]\n'),
    (b'class MutationReport(_Strict):\n',
     b'class MutationCompleteness(_Strict):\n    """Everything that was planned, including what the report\'s mutant list does not hold."""\n    complete: bool            # false: the score does not describe every planned mutant\n    limit_reached: bool       # the mutant budget was used up, so planning itself may have been cut short\n    planned: int = Field(..., ge=0)\n    evaluated: int = Field(..., ge=0)\n    killed: int = Field(..., ge=0)\n    survived: int = Field(..., ge=0)\n    timeout: int = Field(..., ge=0)\n    invalid: int = Field(..., ge=0)\n    inconclusive: int = Field(..., ge=0)\n    untested: int = Field(..., ge=0)\n    not_rescored: int = Field(..., ge=0)  # part of evaluated: scored on the earlier tests only\n    score_denominator: int = Field(..., ge=0)\n\n\nclass MutationReport(_Strict):\n'),
    (b'    mutants: list[Mutant]\n\n    @model_validator(mode="after")\n    def _counts(self):\n',
     b'    mutants: list[Mutant]\n    completeness: Optional[MutationCompleteness] = None  # null: not recorded, never to be read as complete\n\n    @model_validator(mode="after")\n    def _completeness(self):\n        c = self.completeness\n        if c is None:\n            return self\n        if any(getattr(c, k) != getattr(self, k) for k in ("killed", "survived", "timeout", "invalid")) \\\n                or c.evaluated != self.total or c.score_denominator != self.total - self.invalid:\n            raise ValueError("completeness does not agree with the mutant statuses")\n        if c.planned != c.evaluated + c.inconclusive + c.untested or c.not_rescored > c.evaluated:\n            raise ValueError("completeness counts do not add up")\n        if c.complete == bool(c.inconclusive or c.untested or c.not_rescored or c.limit_reached):\n            raise ValueError("a partial analysis cannot be marked complete")\n        return self\n\n    @model_validator(mode="after")\n    def _counts(self):\n'),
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
            reviewed = [data]  # the pinned contract, then the state after each reviewed amendment
            for anchor, amended in AMENDMENTS.get(path, ()):
                data = data.replace(anchor, amended, 1)
                reviewed.append(data)
            if target.exists() and target.read_bytes() not in reviewed:
                if path not in SCHEMAS or not any(compatible_schema(target.read_bytes(), v) for v in reviewed):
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
