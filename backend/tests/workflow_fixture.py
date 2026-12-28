"""A minimal two-job workflow for unit tests, and the shared end-to-end sample that Connect owns
(extension/samples/bank-batch). The Python programs here are hand-written test references, NOT AI
translations."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from app.pipeline.contracts import Budget
from app.pipeline.workflow_contracts import Scenario
from app.schemas import ExecResult, ExecStatus
from app.workflows import execution, graph, runner

ROOT = Path(__file__).resolve().parents[2]
BANK = next((p for p in (ROOT / "extension" / "samples" / "bank-batch",
                         ROOT / ".integration" / "connect" / "extension" / "samples" / "bank-batch")
             if (p / "manifest.json").exists()), None)


CONDITIONAL = next((p for p in (ROOT / "extension" / "samples" / "conditional-batch",
                                ROOT / ".integration" / "connect" / "extension" / "samples" / "conditional-batch")
                    if (p / "manifest.json").exists()), None)


def _program(name: str, assign: str, body: str) -> str:
    return f"""IDENTIFICATION DIVISION.
PROGRAM-ID. {name}.
ENVIRONMENT DIVISION.
INPUT-OUTPUT SECTION.
FILE-CONTROL.
    SELECT SRC ASSIGN TO {assign[0]} ORGANIZATION IS LINE SEQUENTIAL.
    SELECT DST ASSIGN TO {assign[1]} ORGANIZATION IS LINE SEQUENTIAL.
DATA DIVISION.
FILE SECTION.
FD SRC.
COPY NUMREC.
FD DST.
01 OUT-REC PIC X(5).
WORKING-STORAGE SECTION.
01 WS-EOF PIC X VALUE "N".
01 WS-READ PIC 9(5) VALUE 0.
01 WS-BAD PIC 9(5) VALUE 0.
01 WS-TOTAL PIC 9(5) VALUE 0.
PROCEDURE DIVISION.
MAIN-PARA.
    OPEN INPUT SRC OUTPUT DST
    PERFORM UNTIL WS-EOF = "Y"
        READ SRC
            AT END MOVE "Y" TO WS-EOF
            NOT AT END
{body}
        END-READ
    END-PERFORM
"""


def _jcl(job: str, program: str, source: str, target: str) -> str:
    return (f"//{job} JOB\n//RUN EXEC PGM={program}\n//NUMIN DD DSN={source},DISP=SHR\n"
            f"//NUMOUT DD DSN={target},DISP=(NEW,CATLG)\n//SYSOUT DD SYSOUT=*\n")


def _step(program: str, source: str, target: str) -> dict:
    return {"name": "RUN", "program": program, "procedure": None,
            "dd": [{"name": "NUMIN", "dataset": source, "disp": "SHR"},
                   {"name": "NUMOUT", "dataset": target, "disp": "NEW"},
                   {"name": "SYSOUT", "dataset": None, "disp": "NEW"}]}


MANIFEST = {
    "schema_version": "1", "unresolved": [],
    "jobs": [
        {"name": "FILTER", "order": 1, "jcl": "jcl/FILTER.jcl", "steps": [_step("FILTER", "DEMO.IN", "DEMO.MID")]},
        {"name": "TOTAL", "order": 2, "jcl": "jcl/TOTAL.jcl", "max_rc": 4,
         "steps": [_step("TOTAL", "DEMO.MID", "DEMO.OUT")]}],
    "links": [{"from": "FILTER", "to": "TOTAL", "dataset": "DEMO.MID"}],
    "datasets": [{"name": "DEMO.IN", "role": "input", "file": "data/DEMO.IN.txt"}],
}


def project_files() -> dict[str, str]:
    """RC 4 when a line is not a number, 8 when there is no input."""
    filter_body = """                ADD 1 TO WS-READ
                IF NUM-REC IS NUMERIC
                    WRITE OUT-REC FROM NUM-REC
                ELSE
                    ADD 1 TO WS-BAD
                END-IF"""
    return {
        "manifest.json": json.dumps(MANIFEST),
        "data/DEMO.IN.txt": "010\n020\n",
        "jcl/FILTER.jcl": _jcl("FILTER", "FILTER", "DEMO.IN", "DEMO.MID"),
        "jcl/TOTAL.jcl": _jcl("TOTAL", "TOTAL", "DEMO.MID", "DEMO.OUT"),
        "copybooks/NUMREC.cpy": "01 NUM-REC PIC 9(3).\n",
        "cbl/FILTER.cbl": _program("FILTER", ("NUMIN", "NUMOUT"), filter_body) + """    CLOSE SRC DST
    IF WS-READ = 0
        MOVE 8 TO RETURN-CODE
    ELSE
        IF WS-BAD > 0
            MOVE 4 TO RETURN-CODE
        END-IF
    END-IF
    STOP RUN.
""",
        "cbl/TOTAL.cbl": _program("TOTAL", ("NUMIN", "NUMOUT"), "                ADD NUM-REC TO WS-TOTAL") +
        """    WRITE OUT-REC FROM WS-TOTAL
    CLOSE SRC DST
    DISPLAY "TOTAL " WS-TOTAL
    STOP RUN.
""",
    }


def python_modules() -> dict[str, str]:
    return {
        "FILTER": """import os
import sys
lines = open(os.environ.get("DD_NUMIN", "NUMIN")).read().splitlines()
good = [x for x in lines if len(x) == 3 and x.isdigit()]
open(os.environ.get("DD_NUMOUT", "NUMOUT"), "w").write("".join(x + "\\n" for x in good))
sys.exit(8 if not lines else 4 if len(good) < len(lines) else 0)
""",
        "TOTAL": """import os
total = sum(int(x) for x in open(os.environ.get("DD_NUMIN", "NUMIN")).read().splitlines())
open(os.environ.get("DD_NUMOUT", "NUMOUT"), "w").write(f"{total:05d}\\n")
print(f"TOTAL {total:05d}")
""",
    }


def _scenario(name, text, rc, out=None, skipped=()):
    return {"name": name, "inputs": {"DEMO.IN": text},
            "expect": {"rc": rc, "skipped": list(skipped), "datasets": {"DEMO.OUT": out} if out else {}}}


SCENARIOS = [
    _scenario("all_numbers", "010\n020\n", {"FILTER": 0, "TOTAL": 0}, "00030\n"),
    _scenario("one_rejected_rc4", "010\nabc\n005\n", {"FILTER": 4, "TOTAL": 0}, "00015\n"),
    _scenario("empty_input_skips_next_job", "", {"FILTER": 8}, skipped=["TOTAL"]),
]


# ----- the shared end-to-end sample -----

def bank_files() -> dict[str, str]:
    """What Connect uploads: everything except its expected outputs and notes."""
    return {p.relative_to(BANK).as_posix(): p.read_text(encoding="utf-8") for p in sorted(BANK.rglob("*"))
            if p.is_file() and p.relative_to(BANK).parts[0] in ("jcl", "cobol", "copybooks", "data", "manifest.json")}


def bank_expected(name: str) -> str:
    return (BANK / "expected" / name).read_text(encoding="utf-8")


BANK_PYTHON = {
    "ACCTEXT": """with open("CUSTIN") as src, open("ACCTOUT", "w") as out:
    out.writelines(line for line in src if line[5:6] == "A")
""",
    "ACCTINT": """with open("ACCTIN") as src, open("POSTOUT", "w") as out:
    for line in src.read().splitlines():
        cents = int(line[6:15])
        rate = 150 if cents <= 1000000 else 225  # hundredths of a percent
        out.write(f"{line[:6]}{(cents * 10000 + cents * rate + 5000) // 10000:09d}\\n")
""",
    "ACCTRPT": """total = 0
for line in open("POSTIN").read().splitlines():
    cents = int(line[6:15])
    total += cents
    print(f"{line[:5]} {cents // 100}.{cents % 100:02d}")
print(f"TOTAL {total // 100}.{total % 100:02d}")
""",
}


# ----- Connect's conditional sample. The Python is hand-written, NOT an AI translation -----

def conditional_files() -> dict[str, str]:
    return {p.relative_to(CONDITIONAL).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(CONDITIONAL.rglob("*"))
            if p.is_file() and p.relative_to(CONDITIONAL).parts[0] in (
                "jcl", "cobol", "copybooks", "data", "manifest.json")}


def conditional_scenarios() -> dict[str, dict[str, str]]:
    listed = json.loads((CONDITIONAL / "scenarios.json").read_text(encoding="utf-8"))
    return {s["id"]: s["datasets"] for s in listed}


def conditional_expected(name: str) -> str:
    return (CONDITIONAL / "expected" / name).read_text(encoding="utf-8")


CONDITIONAL_PYTHON = {
    "TXNVAL": """import sys
bad = 0
for line in open("TXNIN").read().splitlines():
    if not line[5:12].isdigit():
        bad += 1
        print("REJECTED " + line[:5])
print(f"BAD RECORDS {bad:03d}")
sys.exit(8 if bad else 0)
""",
    "TXNTOT": """total = sum(int(line[5:12]) for line in open("TXNIN").read().splitlines())
open("TOTOUT", "w").write(f"{total:09d}\\n")
print("TOTAL WRITTEN")
""",
}


# ----- skip propagation: FILTER -> MIDDLE (left out when FILTER returns 8) -> LAST -----

def chain_files(last_reads: str) -> dict[str, str]:
    """LAST depends on MIDDLE either through MIDDLE's dataset (DEMO.TWO) or only by declaration."""
    files = project_files()
    jobs = [("FILTER", "FILTER", "DEMO.IN", "DEMO.MID", {}),
            ("MIDDLE", "TOTAL", "DEMO.MID", "DEMO.TWO", {"max_rc": 4}),
            ("LAST", "TOTAL", last_reads, "DEMO.OUT", {} if last_reads == "DEMO.TWO" else {"after": ["MIDDLE"]})]
    links = [{"from": writer, "to": job, "dataset": source} for job, _, source, _, _ in jobs
             for writer, _, _, target, _ in jobs if target == source]
    files["manifest.json"] = json.dumps(MANIFEST | {"links": links, "jobs": [
        {"name": job, "order": i, "jcl": f"jcl/{job}.jcl", "steps": [_step(program, source, target)], **extra}
        for i, (job, program, source, target, extra) in enumerate(jobs, 1)]})
    del files["jcl/TOTAL.jcl"]
    for job, program, source, target, _ in jobs:
        files[f"jcl/{job}.jcl"] = _jcl(job, program, source, target)
    return files


def step_skip_files() -> dict[str, str]:
    """One job: TWO is skipped, THREE tests the skipped step, FOUR needs what TWO did not write."""
    def step(name, program, source, target, cond=""):
        return (f"//{name} EXEC PGM={program}{cond}\n//NUMIN DD DSN={source},DISP=SHR\n"
                f"//NUMOUT DD DSN={target},DISP=(NEW,CATLG)\n")

    files = {p: t for p, t in project_files().items() if p.startswith(("cbl/", "copybooks/"))}
    files["jcl/ONEJOB.jcl"] = ("//ONEJOB JOB\n" + step("ONE", "FILTER", "DEMO.IN", "DEMO.MID")
                               + step("TWO", "TOTAL", "DEMO.MID", "DEMO.TWO", ",COND=(8,NE,ONE)")
                               + step("THREE", "TOTAL", "DEMO.MID", "DEMO.THREE", ",COND=(0,NE,TWO)")
                               + step("FOUR", "TOTAL", "DEMO.TWO", "DEMO.FOUR"))
    return files


# (files, input, [(step, status, return code)], datasets that must / must not exist)
SKIP_CASES = {
    "middle_job_skipped_successor_needs_its_data": (
        lambda: chain_files("DEMO.TWO"), "",
        [("FILTER", "completed", 8), ("MIDDLE", "bypassed", None), ("LAST", "not_executed", None)]),
    "middle_job_skipped_successor_has_its_own_data": (
        lambda: chain_files("DEMO.MID"), "",
        [("FILTER", "completed", 8), ("MIDDLE", "bypassed", None), ("LAST", "completed", 0)]),
    "nothing_skipped": (
        lambda: chain_files("DEMO.TWO"), "010\n020\n",
        [("FILTER", "completed", 0), ("MIDDLE", "completed", 0), ("LAST", "completed", 0)]),
    "middle_step_skipped": (
        step_skip_files, "010\n",
        [("ONE", "completed", 0), ("TWO", "bypassed", None), ("THREE", "completed", 0),
         ("FOUR", "not_executed", None)]),
}


def check_skips(done, expected) -> None:
    name = lambda s: s.step_id.split(".")[0 if s.step_id.endswith(".RUN") else 1]
    assert [(name(s), s.status, s.return_code) for s in done.steps] == expected, [s.stderr for s in done.steps]
    for s in done.steps:
        if s.status == "not_executed":
            assert "input was not produced: DEMO.TWO" in s.stderr and not s.outputs


# ----- running a prepared workflow through the shared runner -----

def run(files: dict[str, str], side: str, modules: dict[str, str], datasets: dict[str, str] | None = None,
        run_step=None):
    """(candidate, execution) for one side, seeded from the project's data files unless replaced."""
    found = graph.intake(files)
    assert found.prepared is not None, found.problems
    candidate = runner.candidate_of(found.prepared, modules)
    scenario = Scenario(id="test", datasets={**found.defaults, **(datasets or {})})
    return candidate, execution.run_workflow(candidate, scenario, side, budget=Budget(), run_step=run_step)


def steps_by_job(done) -> dict:
    return {s.step_id.split(".")[0]: s for s in done.steps}


def check(done, expect: dict) -> None:
    steps = steps_by_job(done)
    assert {job: s.return_code for job, s in steps.items() if s.status == "completed"} == expect["rc"], \
        [(s.step_id, s.status, s.stderr) for s in done.steps]
    assert [job for job, s in steps.items() if s.status == "bypassed"] == expect["skipped"]
    assert all(s.status in ("completed", "bypassed") for s in done.steps)
    for dsn, content in expect["datasets"].items():
        assert done.final_datasets[dsn] == content, dsn


def check_bank(done) -> None:
    assert [(s.step_id, s.status, s.return_code) for s in done.steps] == [
        ("DLYEXTR.EXTRACT", "completed", 0), ("DLYINT.INTEREST", "completed", 0),
        ("DLYRPT.REPORT", "completed", 0)], [s.stderr for s in done.steps]
    for dsn in ("DEMO.BANK.ACTIVE", "DEMO.BANK.POSTED"):
        assert done.final_datasets[dsn] == bank_expected(dsn + ".txt"), dsn
    assert done.steps[2].stdout == bank_expected("DLYRPT.sysout.txt")


# ----- execution outside Docker -----

def local_python(language, source, case, timeout=None, bindings=None) -> ExecResult:
    """NOT the sandbox: runs a trusted test program in a temporary folder. Labelled mock."""
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        (work / "program.py").write_text(source, encoding="utf-8")
        for name, content in case.files.items():
            (work / name).write_text(content, encoding="utf-8", newline="\n")
        done = subprocess.run([sys.executable, "-I", "program.py"], cwd=work, capture_output=True, timeout=30,
                              input=case.stdin.encode())
        outputs = {n: (work / n).read_text(encoding="utf-8") for n in case.output_files if (work / n).exists()}
    return ExecResult(test_case_id=case.id, status=ExecStatus.ok if done.returncode == 0 else ExecStatus.runtime_error,
                      exit_code=done.returncode, stdout=done.stdout.decode().replace("\r\n", "\n"),
                      stderr=done.stderr.decode(), output_files=outputs, execution_mode="mock")
