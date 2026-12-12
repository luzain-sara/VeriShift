"""SAMPLE (fabricated) v1 reports for UI development and contract tests.

Everything here is illustrative. It is NOT the output of any real execution,
verification or mutation run, and is stamped execution_mode="mock" everywhere.
"""
import hashlib

from ..reports import EvidenceReport

SAMPLE_COBOL = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. INTCALC.
      * SAMPLE PROGRAM - NOT VAISHNAVI'S REFERENCE MODULE
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-BAL      PIC S9(7)V99.
       01 WS-RATE     PIC 9V9999.
       01 WS-INT      PIC S9(7)V99.
       01 WS-OUT      PIC -(7)9.99.
       PROCEDURE DIVISION.
           ACCEPT WS-BAL.
           ACCEPT WS-RATE.
           IF WS-BAL > 0
               COMPUTE WS-INT ROUNDED = WS-BAL * WS-RATE / 12
           ELSE
               MOVE 0 TO WS-INT
           END-IF.
           MOVE WS-INT TO WS-OUT.
           DISPLAY WS-OUT.
           STOP RUN.
"""

SAMPLE_PYTHON = """from decimal import Decimal, ROUND_HALF_UP
import sys

# SAMPLE CANDIDATE - illustrative only
bal = Decimal(sys.stdin.readline().strip())
rate = Decimal(sys.stdin.readline().strip())
interest = (bal * rate / 12).quantize(Decimal("0.01"), ROUND_HALF_UP) if bal > 0 else Decimal("0.00")
print(f"{interest:>11}")
"""

SAMPLE_RULES = [
    {"id": "R1", "description": "Monthly interest = balance * annual rate / 12, rounded half-up to cents",
     "cobol_lines": [15, 15]},
    {"id": "R2", "description": "No interest when balance is zero or negative", "cobol_lines": [14, 18]},
]


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _res(tid, out, status="ok", rc=0):
    return {"test_case_id": tid, "status": status, "exit_code": rc, "stdout": out, "stderr": "",
            "output_files": {}, "duration_ms": 0, "truncated": False, "execution_mode": "mock"}


def sample_evidence(run_id: int = 0) -> dict:
    cand = sha(SAMPLE_PYTHON)
    cases = [
        {"test_case_id": "TC1", "origin": "initial", "verdict": "match",
         "cobol": _res("TC1", "      10.00\n"), "python": _res("TC1", "      10.00\n")},
        {"test_case_id": "TC2", "origin": "initial", "verdict": "match",
         "cobol": _res("TC2", "       0.00\n"), "python": _res("TC2", "       0.00\n")},
        {"test_case_id": "TC3", "origin": "heldout", "verdict": "mismatch",
         "cobol": _res("TC3", "      -0.00\n"), "python": _res("TC3", "       0.00\n"),
         "diffs": [{"channel": "stdout", "line": 1, "expected": "      -0.00", "actual": "       0.00"}]},
    ]
    mutants = [
        {"id": "M1", "operator": "ROR", "rule_ids": ["R2"], "line": 8, "col": 89,
         "description": "bal > 0  ->  bal >= 0", "source_sha256": sha("m1"),
         "status": "survived"},
        {"id": "M2", "operator": "AOR", "rule_ids": ["R1"], "line": 8, "col": 12,
         "description": "/ 12  ->  * 12", "source_sha256": sha("m2"),
         "status": "killed", "killed_by": ["TC1"]},
        {"id": "M3", "operator": "ROUNDING", "rule_ids": ["R1"], "line": 8, "col": 50,
         "description": "ROUND_HALF_UP -> ROUND_DOWN", "source_sha256": sha("m3"),
         "status": "survived"},
    ]
    ev = {
        "schema_version": "1", "run_id": run_id, "execution_mode": "mock", "candidate_sha256": cand,
        "verification": {
            "schema_version": "1", "execution_mode": "mock", "cobol_sha256": sha(SAMPLE_COBOL),
            "candidate_sha256": cand, "total": 3, "matched": 2, "mismatched": 1, "errored": 0,
            "cases": cases},
        "mutation": {
            "schema_version": "1", "execution_mode": "mock", "candidate_sha256": cand,
            "total": 3, "killed": 1, "survived": 2, "timeout": 0, "invalid": 0,
            "score": 1 / 3, "mutants": mutants},
        "generated_tests": [
            {"id": "GT1", "target_mutant_ids": ["M1"], "rule_ids": ["R2"],
             "case": {"id": "GT1", "stdin": "0.00\n0.0500\n", "origin": "generated", "rule_ids": ["R2"]},
             "cobol_status": "ok", "kills_target": True, "accepted": True,
             "reason": "Boundary balance = 0 distinguishes > from >="},
        ],
        "repairs": [],
        "unsupported_constructs": [
            {"construct": "COMPUTE ... ON SIZE ERROR", "line": None, "note": "sample entry"}],
        "limitations": ["SAMPLE DATA: no real execution occurred"],
    }
    return EvidenceReport.model_validate(ev).model_dump(mode="json")
