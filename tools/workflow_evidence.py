"""Run Connect's bank sample for real in the sandbox and report what happened, with timings.
Exits nonzero unless both sides ran in Docker and match the sample's expected files. The Python side
is a hand-written reference, not a Gemini candidate. Output lines are GitHub annotations."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.executor import sandbox  # noqa: E402
from app.schemas import Language, TestCase  # noqa: E402
from app.workflows import graph  # noqa: E402
from tests import workflow_fixture as fx  # noqa: E402


def note(title: str, text: str) -> None:
    print(f"::notice title={title}::" + text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"))


def main() -> int:
    ok, why = sandbox.docker_available()
    if not ok or fx.BANK is None:
        print(f"::error title=workflow-evidence::{why or 'sample not found'}")
        return 1
    failures = []
    for label, side in (("cobol", "cobol"), ("python-reference", "python")):
        started = time.monotonic()
        candidate, done = fx.run(fx.bank_files(), side, fx.BANK_PYTHON)
        total = time.monotonic() - started
        lines = [f"total={total:.2f}s candidate={candidate.candidate_sha256[:12]}"]
        for s in done.steps:
            lines.append(f"{s.step_id} {s.status} rc={s.return_code} {s.duration_ms}ms mode={s.execution_mode} "
                         f"runtime={s.runtime_version} image={(s.image_id or '')[:19]}")
        note(f"{label} steps", "\n".join(lines))
        for dsn in ("DEMO.BANK.ACTIVE", "DEMO.BANK.POSTED"):
            made = done.final_datasets.get(dsn, "")
            note(f"{label} {dsn} matches_expected={made == fx.bank_expected(dsn + '.txt')}", made)
        report = done.steps[-1].stdout
        note(f"{label} report matches_expected={report == fx.bank_expected('DLYRPT.sysout.txt')}", report)
        try:
            fx.check_bank(done)
            assert all(s.execution_mode == "docker" for s in done.steps)
        except AssertionError as error:
            failures.append(f"{label}: {str(error)[:600]}")

    if fx.CONDITIONAL is None:
        failures.append("conditional-batch sample not found")
    else:
        report = []  # one annotation: GitHub keeps only ten per step
        for name, datasets in fx.conditional_scenarios().items():
            for side in ("cobol", "python"):
                _, done = fx.run(fx.conditional_files(), side, fx.CONDITIONAL_PYTHON, datasets)
                lines = [f"{s.step_id} {s.status} rc={s.return_code} {s.duration_ms}ms mode={s.execution_mode} "
                         f"{s.stderr}".strip() for s in done.steps]
                lines.append(f"DEMO.VAL.TOTAL={done.final_datasets.get('DEMO.VAL.TOTAL', 'not created').strip()}")
                report += [f"{name} / {side if side == 'cobol' else 'python-reference'}", *lines]
        note("conditional sample", "\n".join(report))

    # where the time goes: an empty program is container start-up; run_batch reports compile time alone
    empty = sandbox.run_case(Language.python, "", TestCase(id="startup"))
    lines = [f"container start-up with an empty Python program: {empty.duration_ms}ms"]
    for program in graph.intake(fx.bank_files()).prepared.programs:
        batch = sandbox.run_batch(Language.cobol, program.cobol_source, [TestCase(id="compile-only")])
        lines.append(f"{program.program} compile container: {batch.compile.duration_ms}ms ({batch.compile.status})")
    note("overhead", "\n".join(lines))
    for failure in failures:
        note("FAILED", failure)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
