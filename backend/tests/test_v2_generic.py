"""Programs other than the loan protocol: translation path, line contracts and filter mutations.
Gemini and the executor are test doubles here; nothing is real COBOL execution."""
import ast
import contextlib
import io
from types import SimpleNamespace

import pytest

from app.pipeline.cobol_syntax import parse
from app.pipeline.gap_inputs import record_variants
from app.pipeline.mutation import retest_mutations

from app.pipeline.contracts import (Budget, GenericProtocol, Modernization, ProtocolSpec, RuleContract,
                                    protocol_for)
from app.pipeline.extraction import extract
from app.pipeline.intelligence import IntelligenceError, modernize, validate_candidate
from app.pipeline.mutation import generate_mutants
from app.pipeline.rule_contracts import CONTRACT, evaluate
from app.pipeline.line_gaps import strengthen_lines
from app.pipeline.mutation import mutate
from app.pipeline.proposals import propose_lines
from app.pipeline.verification import verify
from app.reports import ComparisonPolicy
from app.schemas import ExecResult, ExecuteResponse, TestCase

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
    'COMPUTE T = N / N.\nDISPLAY "T=" T.',                            # division by a variable
    'COMPUTE T = N * 2.\nMOVE T TO E.\nDISPLAY "T=" E.',              # edit capacity not established
    'COMPUTE T = N * 2.\nDISPLAY "T=" T.\nCOMPUTE T = N.',            # changed after it is shown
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


def holds_everywhere(body, observations):
    """observations: (stdin, stdout). Every derived contract must accept them all."""
    report, found = contracts(program(body))
    assert found, report["limitations"]
    parsed = [CONTRACT.validate_python(c["contract"], strict=False) for c in found]
    for stdin, stdout in observations:
        for contract in parsed:
            assert evaluate(contract, [observe(stdin, stdout)])["violating_cases"] == [], (stdin, contract)
    return parsed


def test_evaluate_and_nested_conditions():
    body = """
EVALUATE TRUE
    WHEN N > 100 DISPLAY "BIG"
    WHEN N > 10
        IF N > 50 OR N = 20
            DISPLAY "UPPER"
        ELSE
            DISPLAY "MIDDLE"
        END-IF
    WHEN OTHER DISPLAY "SMALL"
END-EVALUATE.
"""
    seen = [("200\n", "BIG\n"), ("60\n", "UPPER\n"), ("20\n", "UPPER\n"), ("30\n", "MIDDLE\n"), ("5\n", "SMALL\n")]
    parsed = holds_everywhere(body, seen)
    assert len(parsed) == 4
    assert any(evaluate(c, [observe("30\n", "UPPER\n")])["violating_cases"] for c in parsed)


def test_arithmetic_verbs_and_intermediate_truncation():
    body = """
MOVE 1 TO T.
ADD N TO T.
MULTIPLY 3 BY T.
SUBTRACT 1 FROM T.
DIVIDE T BY 7 GIVING T ROUNDED.
DISPLAY "T=" T.
"""
    [contract] = holds_everywhere(body, [("10\n", "T=4.57\n")])  # ((10+1)*3-1)/7
    assert evaluate(contract, [observe("10\n", "T=4.58\n")])["violating_cases"] == ["case"]


def test_conditional_amounts_per_branch():
    body = """
EVALUATE TRUE
    WHEN N < 10 MOVE 1 TO T
    WHEN N < 20 COMPUTE T = N * 2
    WHEN OTHER COMPUTE T = N / 4
END-EVALUATE.
DISPLAY "FEE=" T.
"""
    parsed = holds_everywhere(body, [("5\n", "FEE=1.00\n"), ("12\n", "FEE=24.00\n"), ("21\n", "FEE=5.25\n")])
    assert len(parsed) == 3


TIERS = program("""
IF N > 50
    DISPLAY "HIGH"
ELSE
    DISPLAY "LOW"
END-IF.
""")


def fake_execute(request, **_):
    """Test double: COBOL is imitated by the reference Python; candidates really run."""
    results = []
    for case in request.test_cases:
        source = REFERENCE if request.language == "cobol" else request.source
        out = io.StringIO()
        lines = iter(case.stdin.split("\n"))
        with contextlib.redirect_stdout(out):
            exec(source, {"input": lambda *_: next(lines)})
        results.append(ExecResult(test_case_id=case.id, status="ok", stdout=out.getvalue(), stderr="",
                                  exit_code=0, duration_ms=1, execution_mode="mock"))
    return ExecuteResponse(language=request.language, results=results)


REFERENCE = "n = float(input())\nif n > 50:\n    print('HIGH')\nelse:\n    print('LOW')\n"


def test_surviving_mutant_of_a_generic_program_gets_a_boundary_test():
    cases = [TestCase(id="I1", stdin="60\n", origin="initial")]
    policy, budget = ComparisonPolicy(), Budget()
    baseline = verify(TIERS, REFERENCE, cases, execute=fake_execute, policy=policy, budget=budget)
    rule = [RuleContract(id="R", description="d", cobol_lines=(1,), python_lines=(2,), condition="c",
                         expected_behavior="b")]
    mutations = mutate(REFERENCE, rule, cases, baseline=baseline, execute=fake_execute, policy=policy,
                       budget=budget)
    assert mutations.report.survived
    gap = strengthen_lines(TIERS, REFERENCE, mutations, cases, rule, gemini=Gemini(""), execute=fake_execute,
                           policy=policy, budget=Budget(max_api_calls=0))
    assert any(g.accepted and g.case.stdin in ("50\n", "49.99\n", "50.01\n") for g in gap.generated_tests)
    assert len(gap.cases) > 1
    proposals = propose_lines(TIERS, [c.model_dump() for c in cases], {}, [])
    assert proposals["proposals"] and all(p["expected"] is None for p in proposals["proposals"])
    assert propose_lines(program('DISPLAY "X".').replace("NUMVAL", "TRIM"), [], {}, [])["unsupported"]


def test_lines_that_could_come_from_elsewhere_are_not_claimed():
    for body in ('MOVE "A" TO BAND.\nIF N > 1\n    DISPLAY "A"\nEND-IF.\nDISPLAY BAND.',
                 'DISPLAY "x" WITH NO ADVANCING.\nIF N > 1\n    DISPLAY "A"\nEND-IF.'):
        report, found = contracts(program(body))
        assert found == [] and report["limitations"]


def test_a_moved_constant_is_truncated_not_rounded():
    [contract] = holds_everywhere("""
IF N > 10
    COMPUTE T ROUNDED = N / 3
ELSE
    MOVE 1.005 TO T
END-IF.
DISPLAY "T=" T.
""", [("5\n", "T=1.00\n"), ("11\n", "T=3.67\n")])
    assert evaluate(contract, [observe("5\n", "T=1.01\n")])["violating_cases"] == ["case"]


def test_unusual_pictures_keep_the_other_rules():
    source = program('COMPUTE R = N / 100.\nDISPLAY "R=" R.').replace(
        "01 BAND PIC X(4).", "01 BAND PIC X(4).\n       01 R PIC SV999.")
    report, found = contracts(source)
    assert report["rules"] and found
    report, found = contracts(program('IF N > 1\n    DISPLAY "A"\nEND-IF.').replace("X(10)", "X(500)"))
    assert report["rules"] and found == [] and "limits" in report["limitations"][0]



UNSUPPORTED_INPUT = TIERS.replace("PIC S9(5)V99.", "PIC 9(3)V99.").replace(
    "ACCEPT RAW.", "ACCEPT N.").replace("           COMPUTE N = FUNCTION NUMVAL(RAW).\n", "")


@pytest.mark.parametrize("source", [UNSUPPORTED_INPUT, TIERS.replace("NUMVAL", "TRIM")])
def test_unavailable_test_inputs_are_reported_instead_of_crashing(source):
    cases = [TestCase(id="I1", stdin="60\n", origin="initial")]
    policy, budget = ComparisonPolicy(), Budget()
    baseline = verify(TIERS, REFERENCE, cases, execute=fake_execute, policy=policy, budget=budget)
    rule = [RuleContract(id="R", description="d", cobol_lines=(1,), python_lines=(2,), condition="c",
                         expected_behavior="b")]
    mutations = mutate(REFERENCE, rule, cases, baseline=baseline, execute=fake_execute, policy=policy,
                       budget=budget)

    def never(*_args, **_kwargs):
        raise AssertionError("no proposal or execution is possible without inputs")

    spent = Budget()
    gap = strengthen_lines(source, REFERENCE, mutations, cases, rule, gemini=SimpleNamespace(generate=never),
                           execute=never, policy=policy, budget=spent)
    assert list(gap.cases) == cases and gap.generated_tests == () and gap.witnesses == ()
    assert any(g.startswith("No automated test inputs: ") for g in gap.remaining_gaps)
    assert set(mutations.unresolved) <= set(gap.remaining_gaps)
    assert not spent.used.get("proposals")



def test_record_loop_inputs_are_varied_around_the_limits():
    source = program("""PERFORM UNTIL RAW = "END"
    ACCEPT RAW
    IF N > 0 AND N <= 366
        DISPLAY "OK"
    END-IF
END-PERFORM.""")
    found = [stdin for stdin, _ in record_variants(parse(source), ["100.00|30\nEND\n"], 60)]
    assert "1.00|366\nEND\n" in found and "-0.50|366\nEND\n" in found
    assert all(stdin.endswith("\nEND\n") for stdin in found)


def test_retest_keeps_killed_mutants_without_running_them_again():
    cases = [TestCase(id="I1", stdin="60\n", origin="initial")]
    policy, budget = ComparisonPolicy(), Budget()
    baseline = verify(TIERS, REFERENCE, cases, execute=fake_execute, policy=policy, budget=budget)
    mutations = mutate(REFERENCE, [], cases, baseline=baseline, execute=fake_execute, policy=policy, budget=budget)
    spent = Budget()
    again = retest_mutations(REFERENCE, mutations, cases, baseline=baseline, execute=fake_execute,
                             policy=policy, budget=spent, previous_cases=cases, previous_baseline=baseline)
    assert again.report.model_dump() == mutations.report.model_dump()
    assert spent.used.get("executions", 0) == 0  # nothing was added, so nothing runs again
