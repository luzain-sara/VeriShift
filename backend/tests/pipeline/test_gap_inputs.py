"""Proposals follow each input's declared form; unclear forms are refused. Nothing is executed."""
import pytest

from app.pipeline.cobol_syntax import parse
from app.pipeline.gap_inputs import model, read
from app.pipeline.line_gaps import candidate_inputs


def program(data, body):
    return ("       IDENTIFICATION DIVISION.\n       PROGRAM-ID. T.\n       DATA DIVISION.\n"
            "       WORKING-STORAGE SECTION.\n" + "".join(f"       01 {d}.\n" for d in data)
            + "       PROCEDURE DIVISION.\n       MAIN.\n" + "".join(f"           {b}\n" for b in body)
            + "           STOP RUN.\n")


def column(source, line, existing=()):
    found = candidate_inputs(source, list(existing))
    assert found == candidate_inputs(source, list(existing))  # deterministic
    assert len({s for s, _ in found}) == len(found)
    return {stdin.split("\n")[line - 1] for stdin, _ in found}


def test_digits_are_given_full_width_around_each_boundary():
    source = program(["QTY PIC 9(3)"], ["ACCEPT QTY", "IF QTY > 100", '    DISPLAY "BIG"', "END-IF"])
    values = column(source, 1)
    assert {"099", "100", "101", "000", "999"} <= values
    assert all(len(v) == 3 and v.isdigit() for v in values)


def test_characters_are_given_the_compared_literals_and_something_else():
    source = program(["KIND PIC X", '    88 IS-GOLD VALUE "G"'.strip()],
                     ["ACCEPT KIND", "IF IS-GOLD", '    DISPLAY "G"', "END-IF",
                      'IF KIND = "S"', '    DISPLAY "S"', "END-IF"])
    source = source.replace('       01 88', '           88')
    assert {"G", "S", "Z"} <= column(source, 1)


def test_mixed_inputs_keep_their_order_and_unsigned_numval_is_never_negative():
    source = program(["CODE-IN PIC X(2)", "RAW PIC X(8)", "AMT PIC 9(4)V99"],
                     ["ACCEPT CODE-IN", "ACCEPT RAW", "COMPUTE AMT = FUNCTION NUMVAL(RAW)",
                      'IF CODE-IN = "VP" AND AMT >= 50', '    DISPLAY "D"', "END-IF"])
    assert {"VP", "Z"} <= column(source, 1)
    amounts = column(source, 2)
    assert {"50", "49.99", "50.01"} <= amounts and not any(v.startswith("-") for v in amounts)
    assert "VP\n50\n" in {s for s, _ in candidate_inputs(source, [])}
    fields, _ = model(parse(source))
    assert read(fields, "VP\n-1\n") is None and read(fields, "TOOLONG\n1\n") is None


@pytest.mark.parametrize("data,body,reason", [
    (["AMT PIC 9(3)V99"], ["ACCEPT AMT"], "decimal places"),
    (["T PIC X(4)", "N PIC 9(4)"], ["ACCEPT T", "MOVE T TO N"], "used by MOVE"),
    (["T PIC X(4)"], ["ACCEPT T", "IF T > 5", '    DISPLAY "A"', "END-IF"], "compared with a number"),
    (["N PIC 9(4)"], ["MOVE 1 TO N", "ACCEPT N"], "written only by its ACCEPT"),
])
def test_unclear_input_forms_are_refused_with_a_reason(data, body, reason):
    with pytest.raises(ValueError, match=reason):
        candidate_inputs(program(data, body), [])
