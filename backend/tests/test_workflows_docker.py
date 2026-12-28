"""REAL workflow execution in the sandbox: COBOL originals and the hand-written Python references,
independently, from the same inputs. Skipped unless Docker is reachable."""
import time

import pytest

from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase
from app.workflows import engine, plan as planner
from tests import workflow_fixture as fx

ok, why = sandbox.docker_available()
pytestmark = pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}")


def both_lanes(built, python, inputs, name):
    assert built["supported"], built["issues"]
    results = []
    for language, sources in ((Language.cobol, built["sources"]), (Language.python, python)):
        started = time.monotonic()
        results.append(engine.execute(built["plan"], sources, language, inputs))
        print(f"{name} {language.value}: {time.monotonic() - started:.1f}s "
              f"{[s['duration_ms'] for s in results[-1]['steps']]}")
        assert {s["execution_mode"] for s in results[-1]["steps"] if s["execution_mode"]} == {"docker"}
    return results


@pytest.mark.parametrize("scenario", fx.SCENARIOS, ids=lambda s: s["name"])
def test_both_lanes_meet_the_expected_behaviour_and_agree(scenario):
    cobol, python = both_lanes(planner.build(fx.project_files()), fx.python_modules(), scenario["inputs"],
                               scenario["name"])
    fx.check(cobol, scenario["expect"])
    fx.check(python, scenario["expect"])
    assert cobol["datasets"] == python["datasets"]


@pytest.mark.skipif(fx.BANK is None, reason="Connect's bank-batch sample is not in this checkout")
def test_connect_bank_sample_runs_in_both_lanes():
    built = planner.build(fx.bank_files())
    cobol, python = both_lanes(built, fx.BANK_PYTHON, built["inputs"], "bank-batch")
    fx.check_bank(cobol)
    fx.check_bank(python)
    assert cobol["datasets"] == python["datasets"]


def test_gnucobol_finds_an_unquoted_file_through_its_dd_variable():
    """The file is deliberately NOT called CUSTIN, so only DD_CUSTIN can lead the program to it."""
    source = """IDENTIFICATION DIVISION.
PROGRAM-ID. BINDS.
ENVIRONMENT DIVISION.
INPUT-OUTPUT SECTION.
FILE-CONTROL.
    SELECT SRC ASSIGN TO CUSTIN ORGANIZATION IS LINE SEQUENTIAL.
DATA DIVISION.
FILE SECTION.
FD SRC.
01 REC PIC X(8).
PROCEDURE DIVISION.
    OPEN INPUT SRC
    READ SRC END-READ
    DISPLAY REC
    CLOSE SRC
    STOP RUN.
"""
    case = TestCase(id="dd", files={"renamed.dat": "  AB 1.5\n"})
    result = sandbox.run_case(Language.cobol, source, case, bindings={"CUSTIN": "renamed.dat"})
    assert result.status == ExecStatus.ok, result.stderr
    assert result.stdout == "  AB 1.5\n"  # leading spaces and digits survive


@pytest.mark.parametrize("module, state", [
    ("pass\n", "missing_output"),
    ("raise ValueError('crash')\n", "abended"),
    ("import sys\nsys.exit(1)\n", "abended"),
])
def test_failures_in_the_sandbox_are_not_successes(module, state):
    built = planner.build(fx.project_files())
    result = engine.execute(built["plan"], {**fx.python_modules(), "FILTER": module}, Language.python,
                            built["inputs"])
    assert result["status"] == "failed"
    assert [s["state"] for s in result["steps"]] == [state, "not_reached"]
