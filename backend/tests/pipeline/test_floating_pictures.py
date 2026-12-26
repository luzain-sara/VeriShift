"""Digit capacity of floating-sign pictures. Display under real GnuCOBOL is not exercised here."""
import pytest

from app.pipeline.cobol_syntax import _picture
from app.pipeline.extraction import extract
from app.pipeline.line_contracts import check
from app.pipeline.rule_contracts import CONTRACT


@pytest.mark.parametrize("picture,digits,decimals", [
    ("-(7)9.99", 7, 2), ("+(4)9.99", 4, 2), ("--9", 2, 0), ("++,++9.99", 4, 2), ("-(5)", 4, 0), ("-(3)99.9", 4, 1)])
def test_the_first_sign_of_a_floating_string_holds_no_digit(picture, digits, decimals):
    assert _picture(picture) == ("edited", True, digits, decimals)


@pytest.mark.parametrize("picture,expected", [
    ("Z(6)9.99", ("edited", False, 7, 2)), ("-Z(3)9.99", ("edited", True, 4, 2)), ("9(3).99-", ("edited", True, 3, 2)),
    ("S9(5)V99", ("numeric", True, 5, 2)), ("X(10)", ("alphanumeric", False, 10, 0))])
def test_other_pictures_are_read_as_before(picture, expected):
    assert _picture(picture) == expected


@pytest.mark.parametrize("picture", ["-(5).--", "-(3)Z9", "+(3)-9", "$$,$$9.99-(2)", "-(4)9V99", "ZZ900", "ZZ0.00"])
def test_unmodelled_edited_pictures_are_refused(picture):
    assert _picture(picture)[0] == "other"


def contracts(picture, total="S9(5)V99"):
    source = f"""       IDENTIFICATION DIVISION.
       PROGRAM-ID. T.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 RAW PIC X(10).
       01 AMT PIC S9(5)V99.
       01 TOTAL PIC {total}.
       01 OUT-T PIC {picture}.
       PROCEDURE DIVISION.
       MAIN.
           ACCEPT RAW
           COMPUTE AMT = FUNCTION NUMVAL(RAW)
           COMPUTE TOTAL = AMT * 1.005
           MOVE TOTAL TO OUT-T
           DISPLAY "T=" OUT-T
           STOP RUN.
"""
    return [c["contract"] for r in extract(source)["rules"] for c in r["contracts"]]


def test_contract_through_a_floating_sign_keeps_sign_and_truncation():
    (found,) = contracts("-(7)9.99")
    contract = CONTRACT.validate_python(found, strict=False)
    assert check(contract, "100\n", "T=     100.50\n") is True
    assert check(contract, "-1.99\n", "T=      -1.99\n") is True  # -1.99995 truncates, it does not round
    assert check(contract, "-1.99\n", "T=      -2.00\n") is False


def test_no_contract_when_the_picture_cannot_show_the_whole_value():
    assert not contracts("-(5)9.99", "S9(7)V99") and not contracts("9(7).99", "S9(5)V99")
