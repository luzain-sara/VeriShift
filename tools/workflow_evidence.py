"""Run Connect's bank sample for real in the sandbox and report what happened, with timings.
Exits nonzero unless both lanes ran in Docker and match the sample's expected files. The Python lane
is a hand-written reference, not a Gemini candidate. Output lines are GitHub annotations."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.executor import sandbox  # noqa: E402
from app.schemas import Language, TestCase  # noqa: E402
from app.workflows import engine, plan as planner  # noqa: E402
from tests import workflow_fixture as fx  # noqa: E402


def note(title: str, text: str) -> None:
    print(f"::notice title={title}::" + text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"))


def main() -> int:
    ok, why = sandbox.docker_available()
    if not ok or fx.BANK is None:
        print(f"::error title=workflow-evidence::{why or 'sample not found'}")
        return 1
    built = planner.build(fx.bank_files())
    if not built["supported"]:
        print(f"::error title=workflow-evidence::{built['issues']}")
        return 1
    failures = []
    for label, language, sources in (("cobol", Language.cobol, built["sources"]),
                                     ("python-reference", Language.python, fx.BANK_PYTHON)):
        started = time.monotonic()
        result = engine.execute(built["plan"], sources, language, built["inputs"])
        total = time.monotonic() - started
        lines = [f"status={result['status']} total={total:.2f}s"]
        for s in result["steps"]:
            lines.append(f"{s['job']}.{s['step']} state={s['state']} rc={s['rc']} {s['duration_ms']}ms "
                         f"mode={s['execution_mode']} runtime={s['runtime_version']} image={(s['image_id'] or '')[:19]}")
        note(f"{label} steps", "\n".join(lines))
        for dsn in ("DEMO.BANK.ACTIVE", "DEMO.BANK.POSTED"):
            made = result["datasets"].get(dsn, {}).get("content", "")
            match = made == fx.bank_expected(dsn + ".txt")
            note(f"{label} {dsn} matches_expected={match}", made)
        report = result["steps"][-1]["stdout"]
        match = report == fx.bank_expected("DLYRPT.sysout.txt")
        note(f"{label} report matches_expected={match}", report)
        try:
            fx.check_bank(result)
            assert all(s["execution_mode"] == "docker" for s in result["steps"])
        except AssertionError as error:
            failures.append(f"{label}: {str(error)[:600]}")

    # where the time goes: an empty program is container start-up; run_batch reports compile time alone
    empty = sandbox.run_case(Language.python, "", TestCase(id="startup"))
    lines = [f"container start-up with an empty Python program: {empty.duration_ms}ms"]
    for name, source in built["sources"].items():
        batch = sandbox.run_batch(Language.cobol, source, [TestCase(id="compile-only")])
        lines.append(f"{name} compile container: {batch.compile.duration_ms}ms ({batch.compile.status})")
    note("overhead", "\n".join(lines))
    for failure in failures:
        note("FAILED", failure)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
