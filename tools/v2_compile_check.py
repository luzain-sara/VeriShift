"""Compile every v2 COBOL fixture with the sandbox's GnuCOBOL. Real Docker only.

Copybooks are expanded by the backend's own resolver first, so this compiles the text a run would
execute. Exit 0 when every fixture compiles, 1 when one does not, 2 when Docker is unavailable.

    python tools/v2_compile_check.py
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.executor import sandbox  # noqa: E402
from app.projects.dependencies import resolve_module  # noqa: E402
from app.schemas import Language, TestCase  # noqa: E402

FIXTURES = (  # (folder, program inside it)
    ("samples/banking", "ACCTPOST.cbl"),
    ("samples/banking", "INTPOST.cbl"),
    ("samples/v2/loan_project", "LOANMAIN.cbl"),
    ("samples/v2/rules", "shipping_tiers.cbl"),
    ("samples/v2/rules", "unsupported_flow.cbl"),
    ("evaluation/v2/programs/daily_accrual", "program.cbl"),
    ("evaluation/v2/programs/settlement", "program.cbl"),
    ("evaluation/v2/programs/tiered_late_fee", "program.cbl"),
)


def expanded(folder: str, program: str) -> str:
    base = ROOT / folder
    files = {p.relative_to(base).as_posix(): p.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
             for p in base.rglob("*") if p.suffix in (".cbl", ".cpy")}
    resolved = resolve_module(files, program)
    if resolved["source"] is None:
        raise ValueError(f"copybooks did not resolve: {resolved['issues']}")
    return resolved["source"]


def main() -> int:
    available, why = sandbox.docker_available()
    if not available:
        print(f"NOT RUN: real Docker is required ({why}).")
        return 2
    failed = 0
    for folder, program in FIXTURES:
        # The program is run once with empty input only because a batch needs a case; the run's
        # own result is not judged here.
        compiled = sandbox.run_batch(Language.cobol, expanded(folder, program), [TestCase(id="compile")],
                                     compile_timeout=60, case_timeout=10).compile
        ok = compiled is not None and compiled.status == "ok"
        failed += not ok
        print(f"{folder}/{program}: {compiled.status if compiled else 'no compile step'}")
        if not ok and compiled is not None:
            print(compiled.stderr[:4000])
    print("RESULT:", "PASS" if not failed else f"NOT PASSED ({failed} of {len(FIXTURES)} did not compile)")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
