"""A minimal two-job workflow for unit tests, and the shared end-to-end sample that Connect owns
(extension/samples/bank-batch). The Python programs here are hand-written test references, NOT AI
translations."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from app.schemas import ExecResult, ExecStatus

ROOT = Path(__file__).resolve().parents[2]
BANK = next((p for p in (ROOT / "extension" / "samples" / "bank-batch",
                         ROOT / ".integration" / "connect" / "extension" / "samples" / "bank-batch")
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
    return (f"//{job} JOB\n//RUN EXEC PGM={program}\n//IN DD DSN={source},DISP=SHR\n"
            f"//OUT DD DSN={target},DISP=(NEW,CATLG)\n//SYSOUT DD SYSOUT=*\n")


def _step(program: str, source: str, target: str) -> dict:
    return {"name": "RUN", "program": program, "procedure": None,
            "dd": [{"name": "IN", "dataset": source, "disp": "SHR"},
                   {"name": "OUT", "dataset": target, "disp": "NEW"},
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
    """RC 4 when a line is not a number, 8 when there is no input. FILTER names its files with
    literals, TOTAL with bare words: both bind to DD names."""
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
        "cbl/FILTER.cbl": _program("FILTER", ('"IN"', '"OUT"'), filter_body) + """    CLOSE SRC DST
    IF WS-READ = 0
        MOVE 8 TO RETURN-CODE
    ELSE
        IF WS-BAD > 0
            MOVE 4 TO RETURN-CODE
        END-IF
    END-IF
    STOP RUN.
""",
        "cbl/TOTAL.cbl": _program("TOTAL", ("IN", "OUT"), "                ADD NUM-REC TO WS-TOTAL") +
        """    WRITE OUT-REC FROM WS-TOTAL
    CLOSE SRC DST
    DISPLAY "TOTAL " WS-TOTAL
    STOP RUN.
""",
    }


def python_modules() -> dict[str, str]:
    return {
        "FILTER": """import os, sys
lines = open(os.environ["DD_IN"]).read().splitlines()
good = [x for x in lines if len(x) == 3 and x.isdigit()]
open(os.environ["DD_OUT"], "w").write("".join(x + "\\n" for x in good))
sys.exit(8 if not lines else 4 if len(good) < len(lines) else 0)
""",
        "TOTAL": """import os
total = sum(int(x) for x in open(os.environ["DD_IN"]).read().splitlines())
open(os.environ["DD_OUT"], "w").write(f"{total:05d}\\n")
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
    "ACCTEXT": """import os
with open(os.environ["DD_CUSTIN"]) as src, open(os.environ["DD_ACCTOUT"], "w") as out:
    out.writelines(line for line in src if line[5:6] == "A")
""",
    "ACCTINT": """import os
with open(os.environ["DD_ACCTIN"]) as src, open(os.environ["DD_POSTOUT"], "w") as out:
    for line in src.read().splitlines():
        cents = int(line[6:15])
        rate = 150 if cents <= 1000000 else 225  # hundredths of a percent
        out.write(f"{line[:6]}{(cents * 10000 + cents * rate + 5000) // 10000:09d}\\n")
""",
    "ACCTRPT": """import os
total = 0
for line in open(os.environ["DD_POSTIN"]).read().splitlines():
    cents = int(line[6:15])
    total += cents
    print(f"{line[:5]} {cents // 100}.{cents % 100:02d}")
print(f"TOTAL {total // 100}.{total % 100:02d}")
""",
}


def check_bank(result: dict) -> None:
    assert result["status"] == "completed", [(s["job"], s["state"], s["reason"], s["stderr"]) for s in result["steps"]]
    assert [(s["job"], s["rc"]) for s in result["steps"]] == [("DLYEXTR", 0), ("DLYINT", 0), ("DLYRPT", 0)]
    for dsn in ("DEMO.BANK.ACTIVE", "DEMO.BANK.POSTED"):
        assert result["datasets"][dsn]["content"] == bank_expected(dsn + ".txt"), dsn
    assert result["steps"][2]["stdout"] == bank_expected("DLYRPT.sysout.txt")


# ----- execution outside Docker -----

def local_python(language, source, case, bindings=None) -> ExecResult:
    """NOT the sandbox: runs a trusted test program in a temporary folder. Labelled mock."""
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        (work / "program.py").write_text(source, encoding="utf-8")
        for name, content in case.files.items():
            (work / name).write_text(content, encoding="utf-8", newline="\n")
        env = {**os.environ, **{f"DD_{dd}": str(work / name) for dd, name in (bindings or {}).items()}}
        done = subprocess.run([sys.executable, "-I", "program.py"], cwd=work, env=env, capture_output=True,
                              timeout=30)
        outputs = {n: (work / n).read_text(encoding="utf-8") for n in case.output_files if (work / n).exists()}
    return ExecResult(test_case_id=case.id, status=ExecStatus.ok if done.returncode == 0 else ExecStatus.runtime_error,
                      exit_code=done.returncode, stdout=done.stdout.decode().replace("\r\n", "\n"),
                      stderr=done.stderr.decode(), output_files=outputs, execution_mode="mock")


def check(result: dict, expect: dict) -> None:
    rc = {s["job"]: s["rc"] for s in result["steps"] if s["state"] == "succeeded"}
    assert result["status"] == "completed", [(s["job"], s["state"], s["reason"], s["stderr"]) for s in result["steps"]]
    assert rc == expect["rc"]
    assert [s["job"] for s in result["steps"] if s["state"] == "skipped_condition"] == expect["skipped"]
    for dsn, content in expect["datasets"].items():
        assert result["datasets"][dsn]["content"] == content, dsn
