from types import SimpleNamespace

from app.pipeline.localize import differential_failures

COBOL = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. T.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 N PIC 9.
       PROCEDURE DIVISION.
       MAIN.
           DISPLAY "FEE=" N
           DISPLAY "FEE-TAX=" N
           STOP RUN.
"""


def failing(channel, expected, actual):
    diff = SimpleNamespace(channel=channel, line=1, expected=expected, actual=actual)
    return [SimpleNamespace(test_case_id="A", verdict="mismatch", diffs=[diff])]


def test_a_differing_line_is_linked_only_to_the_statement_with_its_label():
    (found,) = differential_failures(COBOL, failing("stdout", "FEE-TAX=1\n", "FEE-TAX=2\n"))[0]["differences"]
    assert found["cobol_lines"] == [9] and found["localization"] == "display_statement_with_this_label"


def test_what_cannot_be_located_says_so():
    for case in (failing("stdout", "OTHER\n", "X\n"), failing("exit_code", "0", "1")):
        (found,) = differential_failures(COBOL, case)[0]["differences"]
        assert found["cobol_lines"] == [] and found["localization"] == "unavailable"
