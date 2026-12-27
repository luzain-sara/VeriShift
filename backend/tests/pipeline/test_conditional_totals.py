"""Totals updated inside an IF: both outcomes are stated only when the source establishes both."""
import pytest

from app.pipeline.extraction import extract
from app.pipeline.line_contracts import check
from app.pipeline.rule_contracts import CONTRACT

PROGRAM = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. T.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-IN PIC X(10).
       01 AMT PIC S9(5)V99.
       01 TOTAL PIC S9(5)V99{value}.
       01 HITS PIC 9(3) VALUE 0.
       01 OUT-T PIC -Z(6)9.99.
       PROCEDURE DIVISION.
       MAIN.
           ACCEPT WS-IN
           COMPUTE AMT = FUNCTION NUMVAL(WS-IN)
{body}
           MOVE TOTAL TO OUT-T
           DISPLAY "T=" OUT-T
           STOP RUN.
"""


def contracts(body, value=""):
    found = extract(PROGRAM.format(body=body, value=value))
    return [c["contract"] for r in found["rules"] for c in r["contracts"]], found["limitations"]


def guarded(update, other=""):
    return f"           IF AMT > 100\n               {update}\n{other}           END-IF"


@pytest.mark.parametrize("body,value,below,above", [
    (guarded("ADD AMT TO TOTAL\n               ADD 1 TO HITS"), " VALUE 0", "0.00", "200.00"),
    ("           COMPUTE TOTAL = AMT * 2\n" + guarded("ADD 5 TO TOTAL"), "", "100.00", "405.00"),
    ("           MOVE 7 TO TOTAL\n" + guarded("CONTINUE", "           ELSE\n               ADD AMT TO TOTAL\n")
     .replace("               CONTINUE", "               ADD 1 TO HITS"), "", "57.00", "7.00"),
])
def test_both_outcomes_are_checked(body, value, below, above):
    (found,), _ = contracts(body, value)
    contract = CONTRACT.validate_python(found, strict=False)
    for amount, shown in (("50", below), ("200", above)):
        assert check(contract, f"{amount}\n", f"T= {shown}\n") is True, (amount, shown)
        assert check(contract, f"{amount}\n", "T= 999.99\n") is False


def test_a_total_without_an_established_start_yields_no_contract_and_says_where():
    found, notes = contracts(guarded("ADD AMT TO TOTAL"))
    assert not found and any("TOTAL is not established" in note for note in notes)
    found, notes = contracts(guarded("ADD AMT TO TOTAL") + "\n" + guarded("ADD 1 TO TOTAL"), " VALUE 0")
    assert not found and any("lines 15, 18" in note for note in notes)
