"""Deterministic rule extraction. No compiler, Docker or model is involved here; executions come from
the mock pipeline used by the other runtime tests."""
from decimal import Decimal
import json
from pathlib import Path

import pytest

from app.pipeline.cobol_syntax import parse
from app.pipeline.extraction import MAX_CALLERS, MAX_EARLIER_WHENS, MAX_RULES, extract, render
from app.pipeline.rule_contracts import CONTRACT, expected_output
from tests.test_pipeline_runtime import api, create, gemini, wait  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[2]
LOAN = (ROOT / "samples" / "loan_processing.cob").read_text(encoding="utf-8")
SHIPPING = (ROOT / "samples" / "v2" / "rules" / "shipping_tiers.cbl").read_text(encoding="utf-8")
FLOW = (ROOT / "samples" / "v2" / "rules" / "unsupported_flow.cbl").read_text(encoding="utf-8")
ALL_LOAN = {"range_rejection:balance", "range_rejection:rate", "range_rejection:days",
            "rounded_product:interest", "conditional_amount:penalty", "sum:total"}


def contracts(report) -> dict[str, dict]:
    return {f"{c['contract']['type']}:{c['contract'].get('field') or c['contract'].get('output')}": c["contract"]
            for rule in report["rules"] for c in rule["contracts"]}


def changed(old: str, new: str) -> str:
    assert old in LOAN, old
    return LOAN.replace(old, new, 1)


def test_loan_program_contracts():
    report = extract(LOAN)
    found = contracts(report)
    assert set(found) == ALL_LOAN and report["limitations"] == [] and report["unsupported"] == []
    assert (found["range_rejection:rate"]["min"], found["range_rejection:rate"]["max"]) == ("0", "100")
    assert found["range_rejection:balance"]["max"] is None
    interest = found["rounded_product:interest"]
    assert (interest["factors"], interest["divisor"], interest["rounding"]) == \
        (["balance", "rate"], "100", "ROUND_HALF_UP")
    assert interest["when"] == [{"field": "balance", "op": ">", "value": "0"}]
    penalty = found["conditional_amount:penalty"]
    assert (penalty["then"], penalty["otherwise"]) == ("500.00", "0")
    assert [(c["field"], c["op"], c["value"]) for c in penalty["when"]] == \
        [("balance", ">", "0"), ("days", ">", "30")]
    assert found["sum:total"]["terms"] == ["balance", "interest", "penalty"]


def test_every_rule_is_traceable_and_labelled():
    report = extract(LOAN)
    lines = LOAN.splitlines()
    assert len({r["id"] for r in report["rules"]}) == len(report["rules"])
    for rule in report["rules"]:
        assert rule["extraction"] == "deterministic" and rule["proven"] is False
        assert rule["lines"] and all(1 <= n <= len(lines) for n in rule["lines"])
        assert all(c["provenance"] == "derived_from_source" for c in rule["contracts"])
    threshold = next(r for r in report["rules"] if r["condition_text"] == "WS-DAYS-OVERDUE > 30")
    assert "WS-DAYS-OVERDUE > 30" in lines[threshold["lines"][0] - 1]
    assert threshold["guards"] == ["WS-OUTSTANDING > 0"]
    assert [c["from"] for c in threshold["reached_via"]] == ["PROCESS-RECORD"]
    assert {i["name"]: (i["signed"], i["integer_digits"], i["decimal_digits"])
            for i in report["data_items"]}["WS-OUTSTANDING"] == (True, 9, 2)
    assert extract(LOAN) == report  # deterministic


def test_truncation_without_rounded():
    found = contracts(extract(changed("COMPUTE WS-INTEREST ROUNDED", "COMPUTE WS-INTEREST")))
    assert found["rounded_product:interest"]["rounding"] == "ROUND_DOWN"


def test_a_second_write_removes_the_contracts_that_depend_on_it():
    found = contracts(extract(changed("    MOVE WS-INTEREST TO WS-INTEREST-EDIT",
                                      "    ADD 1 TO WS-PENALTY\n    MOVE WS-INTEREST TO WS-INTEREST-EDIT")))
    assert set(found) == ALL_LOAN - {"conditional_amount:penalty", "sum:total"}


def test_an_unsigned_input_variable_is_not_trusted():
    found = contracts(extract(changed("PIC S9(9)V99.", "PIC 9(9)V99.")))  # NUMVAL would drop the sign
    assert "range_rejection:balance" not in found and "rounded_product:interest" not in found


@pytest.mark.parametrize("old,new", [
    # changed after it was copied to the print field
    ("    DISPLAY \"RESULT|\"\n        FUNCTION TRIM(WS-LOAN-ID)\n        \"|SUCCESS|\"",
     "    MOVE 1 TO WS-PENALTY\n    DISPLAY \"RESULT|\"\n        FUNCTION TRIM(WS-LOAN-ID)\n"
     "        \"|SUCCESS|\""),
    # the print field is filled only sometimes
    ("    MOVE WS-PENALTY TO WS-PENALTY-EDIT\n",
     "    IF WS-DAYS-OVERDUE > 0\n        MOVE WS-PENALTY TO WS-PENALTY-EDIT\n    END-IF\n"),
])
def test_no_amount_contract_when_the_shown_value_may_differ(old, new):
    found = contracts(extract(changed(old, new)))
    assert not [k for k in found if not k.startswith("range_rejection")]


@pytest.mark.parametrize("old,new", [
    # a jump, a stop, or a flag that is set twice or ORed with something else
    ("    MOVE \"Y\" TO WS-VALID\n", "    MOVE \"Y\" TO WS-VALID\n    GO TO CALCULATE-LOAN\n"),
    ("    IF WS-LOAN-ID = SPACES\n", "    IF WS-LOAN-ID = SPACES\n        STOP RUN\n"),
    ("    ADD 1 TO WS-RECORD-COUNT.", "    MOVE \"Y\" TO WS-VALID\n    ADD 1 TO WS-RECORD-COUNT."),
    ("    IF WS-VALID = \"Y\"\n        PERFORM CALCULATE-LOAN",
     "    IF WS-VALID = \"Y\" OR WS-LOAN-ID = \"VIP\"\n        PERFORM CALCULATE-LOAN"),
    # the calculation only runs for some accepted records
    ("        PERFORM CALCULATE-LOAN", "        IF WS-DAYS-OVERDUE > 0\n            PERFORM CALCULATE-LOAN\n"
     "        END-IF"),
    # inputs that are not converted the same way for every record
    ("        COMPUTE WS-OUTSTANDING =\n            FUNCTION NUMVAL(WS-BALANCE-TEXT)",
     "        IF WS-LOAN-ID NOT = SPACES\n            COMPUTE WS-OUTSTANDING = FUNCTION NUMVAL(WS-BALANCE-TEXT)\n"
     "        END-IF"),
    ("01 WS-VALID            PIC X.", "01 WS-VALID            PIC X.\n01 WS-X REDEFINES WS-VALID PIC X."),
    ("PROCESS-RECORD.\n", "PROCESS-RECORD SECTION.\n"),
])
def test_no_contract_when_the_data_flow_is_not_certain(old, new):
    report = extract(changed(old, new))
    assert contracts(report) == {} and report["limitations"] and report["rules"]


def test_a_range_check_after_the_calculation_is_not_a_rejection():
    start = LOAN.index("        IF WS-OUTSTANDING < ZERO")
    end = LOAN.index("        END-IF\n", start) + len("        END-IF\n")
    check = LOAN[start:end]
    moved = LOAN.replace(check, "").replace("    ADD 1 TO WS-RECORD-COUNT.", check + "    ADD 1 TO WS-RECORD-COUNT.")
    assert not [k for k in contracts(extract(moved)) if k.startswith("range_rejection")]


def test_inclusive_bounds_and_negated_guards():
    found = contracts(extract(changed("WS-INTEREST-RATE > 100", "WS-INTEREST-RATE >= 100")))
    assert found["range_rejection:rate"]["max"] == "99.99"
    both = changed("        IF WS-DAYS-OVERDUE > 30\n            MOVE 500.00 TO WS-PENALTY\n        END-IF",
                   "        IF WS-DAYS-OVERDUE <= 30\n            MOVE 0 TO WS-PENALTY\n        ELSE\n"
                   "            MOVE 500.00 TO WS-PENALTY\n        END-IF")
    # two writes under one guard set: not one of the supported forms
    assert "conditional_amount:penalty" not in contracts(extract(both))


def test_if_else_pair_of_constants():
    source = changed("    MOVE ZERO TO WS-INTEREST\n                 WS-PENALTY\n",
                     "    MOVE ZERO TO WS-INTEREST\n")
    source = source.replace("        IF WS-DAYS-OVERDUE > 30\n            MOVE 500.00 TO WS-PENALTY\n        END-IF\n",
                            "", 1)
    source = source.replace("    COMPUTE WS-TOTAL-DUE ROUNDED", "    IF WS-DAYS-OVERDUE > 30\n"
                            "        MOVE 500.00 TO WS-PENALTY\n    ELSE\n        MOVE 25 TO WS-PENALTY\n"
                            "    END-IF\n    COMPUTE WS-TOTAL-DUE ROUNDED")
    penalty = contracts(extract(source))["conditional_amount:penalty"]
    assert (penalty["then"], penalty["otherwise"], penalty["when"][0]["value"]) == ("500.00", "25", "30")


def test_a_guarded_contract_says_nothing_outside_its_guard():
    interest = CONTRACT.validate_python(contracts(extract(LOAN))["rounded_product:interest"], strict=False)
    record = {"loan_id": "A", "balance": Decimal("100.10"), "rate": Decimal("5"), "days": Decimal(0)}
    assert expected_output(interest, record) == {"interest": Decimal("5.01")}
    assert expected_output(interest, record | {"balance": Decimal(0)}) is None


def test_evaluate_condition_names_and_other_verbs():
    report = extract(SHIPPING)
    branches = [r for r in report["rules"] if r["kind"] == "evaluate_branch"]
    assert [r["condition_text"] for r in branches] == ["WS-WEIGHT <= 1", "WS-WEIGHT <= 10", None]
    assert branches[2]["guards"] == ["NOT (WS-WEIGHT <= 1)", "NOT (WS-WEIGHT <= 10)"]
    zone = next(r for r in report["rules"] if "ZONE" in (r["condition_text"] or ""))
    assert zone["condition_text"] == "NOT (WS-ZONE = 1 OR WS-ZONE = 2)"
    assert any(r["kind"] == "record_processing" and "ADD 1 TO WS-COUNT" in r["actions"] for r in report["rules"])
    assert any(r["kind"] == "validation" for r in report["rules"])
    assert contracts(report) == {} and report["limitations"]  # not the loan protocol


def test_unsupported_semantics_are_reported():
    report = extract(FLOW)
    reasons = {reason for rule in report["rules"] for reason in rule["reasons"]}
    assert "abbreviated combined relation" in reasons
    assert "subscript or reference modification of WS-SLOT" in reasons
    assert any(r["semantics"] == "ambiguous" for r in report["rules"])
    constructs = " | ".join(u["construct"] for u in report["unsupported"])
    assert "GO changes control flow" in constructs and "error or end clause" in constructs
    assert contracts(report) == {}


@pytest.mark.parametrize("source", [
    "", "PROCEDURE DIVISION.", "PROCEDURE DIVISION.\nIF", "PROCEDURE DIVISION.\nEVALUATE TRUE WHEN",
    "PROCEDURE DIVISION.\nIF " + "(" * 500 + "A" + ")" * 500 + " = 1 DISPLAY 1.",
    "PROCEDURE DIVISION.\n" + "IF A = 1 " * 500 + "DISPLAY 1.",
    "PROCEDURE DIVISION.\nCOMPUTE X = " + "1 + " * 5000 + "1.",
    "PROCEDURE DIVISION.\nPERFORM UNTIL\nMOVE TO\nUNSTRING INTO\nCOMPUTE = .",
    "DATA DIVISION.\n01 X PIC 9(999999999) VALUE ???.\nPROCEDURE DIVISION.\nSTOP RUN.",
])
def test_malformed_input_never_raises(source):
    report = extract(source)
    assert contracts(report) == {} and isinstance(report["rules"], list)


@pytest.mark.parametrize("source", [
    "PROCEDURE DIVISION.\nM.\n" + "PERFORM P\n" * 4000 + "STOP RUN.\nP.\n" + "IF A = 1 CONTINUE END-IF\n" * 4000,
    "PROCEDURE DIVISION.\nEVALUATE X\n" + "WHEN 1 CONTINUE\n" * 3000 + "END-EVALUATE.\n",
])
def test_output_stays_proportionate_to_the_source(source):
    report = extract(source)
    assert len(report["rules"]) <= MAX_RULES and len(json.dumps(report)) < 10_000_000
    assert all(len(r["reached_via"]) <= MAX_CALLERS and len(r["guards"]) <= MAX_EARLIER_WHENS
               for r in report["rules"])


def test_render_and_parse_round_trip_of_words():
    program = parse("PROCEDURE DIVISION.\nIF A IS GREATER THAN OR EQUAL TO 5 AND B IS NOT EQUAL TO \"x\"\n"
                    "    DISPLAY 1\nEND-IF.")
    condition = program.paragraphs[0][1][0].condition
    assert render(condition) == 'A >= 5 AND NOT (B = "x")'


# ---------- API ----------

def test_project_rules_trace_into_copybooks(api):
    sample = ROOT / "samples" / "v2" / "loan_project"
    files = [{"path": p.relative_to(sample).as_posix(), "content": p.read_text(encoding="utf-8")}
             for p in sorted(sample.rglob("*")) if p.is_file()]
    project = api.post("/api/projects", json={"name": "rules"}).json()["id"]
    assert api.post(f"/api/projects/{project}/import", json={"files": files}).status_code == 201
    body = api.get(f"/api/projects/{project}/rules", params={"module_path": "LOANMAIN.cbl"}).json()
    assert body["complete"] and set(contracts(body)) == ALL_LOAN
    interest = next(r for r in body["rules"] if "COMPUTE WS-INTEREST ROUNDED" in r["actions"][0])
    assert [ref["path"] for ref in interest["source_refs"]] == ["copybooks/CALC-LOAN.cpy"]

    missing = [f for f in files if not f["path"].endswith("CALC-LOAN.cpy")]
    api.post(f"/api/projects/{project}/import", json={"files": missing})
    body = api.get(f"/api/projects/{project}/rules", params={"module_path": "LOANMAIN.cbl"}).json()
    assert not body["complete"] and contracts(body) == {} and body["dependency_issues"]
    assert api.get(f"/api/projects/{project}/rules", params={"module_path": "no.cbl"}).status_code == 404


def test_run_rules_are_checked_against_recorded_executions_and_can_be_reviewed(api):
    idle = create(api, cobol_source=LOAN, test_cases=None)["id"]
    before = api.get(f"/api/runs/{idle}/extracted-rules").json()
    assert {c["verification_status"] for r in before["rules"] for c in r["contracts"]} == {"not_run"}
    run_id = create(api, cobol_source=LOAN)["id"]
    assert wait(api, run_id)["status"] == "completed"

    body = api.get(f"/api/runs/{run_id}/extracted-rules").json()
    assert body["execution_mode"] == "mock"
    statuses = {c["contract"]["type"]: c["verification_status"] for r in body["rules"] for c in r["contracts"]}
    assert "not_run" not in statuses.values()

    proposals = api.get(f"/api/runs/{run_id}/test-proposals").json()["proposals"]
    assert proposals and all(p["expected"] is None and p["test_case"]["rule_ids"] == [] for p in proposals)
    assert all(p["expected_source"] == "original_cobol_execution_required" for p in proposals)

    total = next(r for r in body["rules"] if any(c["contract"]["type"] == "sum" for c in r["contracts"]))
    reviewed = api.post(f"/api/runs/{run_id}/rules/{total['id']}/contract",
                               json={"reviewer": "asha", "contract": total["contracts"][0]["contract"]})
    assert reviewed.status_code == 201
    assert [c["provenance"] for c in reviewed.json()["contracts"]] == ["derived_from_source", "human_reviewed"]
    assert api.post(f"/api/runs/{run_id}/rules/X-nothing/contract",
                           json={"reviewer": "asha", "contract": total["contracts"][0]["contract"]}
                           ).status_code == 404
    export = api.get(f"/api/runs/{run_id}/export").json()
    assert export["provenance"]["extraction"]["extractor"] == body["extractor"]
