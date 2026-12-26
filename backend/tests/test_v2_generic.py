"""Programs other than the loan protocol: translation path, line contracts and filter mutations.
Gemini and the executor are test doubles here; nothing is real COBOL execution."""
import ast
from types import SimpleNamespace

import pytest

from app.pipeline.contracts import (Budget, GenericProtocol, Modernization, ProtocolSpec, RuleContract,
                                    protocol_for)
from app.pipeline.extraction import extract
from app.pipeline.intelligence import IntelligenceError, modernize, validate_candidate
from app.pipeline.mutation import generate_mutants
from app.pipeline.rule_contracts import CONTRACT, evaluate

HEADER = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. G.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 RAW PIC X(10).
       01 N PIC S9(5)V99.
       01 T PIC S9(7)V99.
       01 E PIC -(6)9.99.
       01 W PIC -Z(7)9.99.
       01 BAND PIC X(4).
       PROCEDURE DIVISION.
           ACCEPT RAW.
           COMPUTE N = FUNCTION NUMVAL(RAW).
"""


def program(body: str) -> str:
    return HEADER + "".join(f"           {line}\n" for line in body.strip().splitlines()) + "           STOP RUN.\n"


PRICING = program("""
IF N < 0 OR N > 100
    DISPLAY "OUT OF RANGE"
ELSE
    DISPLAY "IN RANGE"
END-IF.
IF N > 50
    MOVE "HIGH" TO BAND
ELSE
    MOVE "LOW" TO BAND
END-IF.
COMPUTE T ROUNDED = N * 1.175.
MOVE T TO W.
DISPLAY "BAND=" BAND.
DISPLAY "T=" W.
""")


def contracts(source):
    report = extract(source)
    return report, [c for rule in report["rules"] for c in rule["contracts"]]


def observe(stdin, stdout):
    return ("case", stdin, SimpleNamespace(status="ok", truncated=False, stdout=stdout))


def test_line_contracts_are_derived_and_checked_against_outputs():
    report, found = contracts(PRICING)
    assert report["limitations"] == []
    assert all(c["provenance"] == "derived_from_source" for c in found)
    by_key = {c["contract"].get("label") or c["contract"]["then"]: CONTRACT.validate_python(c["contract"], strict=False)
              for c in found}
    assert set(by_key) == {"OUT OF RANGE", "BAND=HIGH", "T="}
    good = observe("60\n", "IN RANGE\nBAND=HIGH\nT=       70.50\n")
    for contract in by_key.values():
        assert evaluate(contract, [good]) == {"records_checked": 1, "violating_cases": [], "unsupported_cases": []}
    bad = observe("60\n", "OUT OF RANGE\nBAND=LOW \nT=       70.49\n")
    for contract in by_key.values():
        assert evaluate(contract, [bad])["violating_cases"] == ["case"]
    # Values COBOL would truncate, or text that is not a number, are not judged.
    for stdin in ("1234567\n", "1.234\n", "abc\n", "12345678901\n"):
        assert evaluate(by_key["T="], [observe(stdin, "")])["unsupported_cases"] == ["case"]


def test_conditional_numeric_assignment():
    _, found = contracts(program("""
MOVE 0 TO T.
IF N > 10
    COMPUTE T = N - 10
END-IF.
DISPLAY "OVER=" T.
"""))
    [value] = [c["contract"] for c in found]
    contract = CONTRACT.validate_python(value, strict=False)
    assert evaluate(contract, [observe("12.50\n", "OVER=+0000002.50\n")])["violating_cases"] == []
    assert evaluate(contract, [observe("5\n", "OVER=+0000000.00\n")])["violating_cases"] == []
    assert evaluate(contract, [observe("12.50\n", "OVER=+0000000.00\n")])["violating_cases"] == ["case"]


@pytest.mark.parametrize("body", [
    'ADD 1 TO N.\nDISPLAY "N=" N.',                                   # unsupported verb
    'COMPUTE T = N * 2 + 1.\nDISPLAY "T=" T.',                        # mixed arithmetic
    'COMPUTE T = N * 2.\nMOVE T TO E.\nDISPLAY "T=" E.',              # edit capacity not established
    'COMPUTE T = N * 2.\nDISPLAY "T=" T.\nCOMPUTE T = N.',            # changed after or twice
    'IF N > T\n    DISPLAY "A"\nEND-IF.',                             # not a constant comparison
    'IF N > 1\n    DISPLAY "A"\nEND-IF.\nDISPLAY "A".',               # ambiguous line
])
def test_ambiguous_programs_stay_unverified(body):
    report, found = contracts(program(body))
    assert found == [] and report["limitations"]


RULE = RuleContract(id="R", description="d", cobol_lines=(1,), python_lines=(1,), condition="c",
                    expected_behavior="b")


class Gemini:
    def __init__(self, candidate):
        self.candidate, self.prompts = candidate, []

    def generate(self, prompt, schema, **_):
        self.prompts.append(prompt)
        return Modernization(candidate=self.candidate, explanation="e", rules=(RULE,))


def test_generic_translation_needs_no_loan_markers():
    assert isinstance(protocol_for(PRICING), GenericProtocol)
    gemini = Gemini("n = input()\nprint(n)\n")
    result = modernize(PRICING, protocol_for(PRICING), [], gemini=gemini, budget=Budget())
    assert result.candidate == gemini.candidate and "BATCH_COMPLETE" not in gemini.prompts[0]
    with pytest.raises(IntelligenceError):
        validate_candidate(gemini.candidate, ProtocolSpec())
    with pytest.raises(IntelligenceError):
        validate_candidate("import requests\n", GenericProtocol())


def test_record_filters_are_mutated_only_in_the_extended_set():
    source = ("def f(rows):\n"
              "    for row in rows:\n"
              "        if not row:\n            continue\n"
              "        if row['qty'] < 1:\n            continue\n"
              "    return [r for r in rows if r['kind'] == 'A']\n")
    rule = [RuleContract(id="R", description="d", cobol_lines=(1,), python_lines=(5, 7), condition="c",
                         expected_behavior="b")]
    assert not [p for p in generate_mutants(source, rule, budget=Budget()) if p.operator.startswith("filter_")]
    plans = [p for p in generate_mutants(source, rule, budget=Budget(), extended=True)
             if p.operator.startswith("filter_")]
    assert sorted((p.operator, p.line) for p in plans) == [
        ("filter_negation", 5), ("filter_negation", 7), ("filter_removal", 5), ("filter_removal", 7)]
    assert all(ast.parse(p.source) and list(p.rule_ids) == ["R"] for p in plans)
