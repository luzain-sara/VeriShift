"""Versions, decision binding, rule contracts, test/repair proposals and export.
MOCKED Docker and fake Gemini clients: nothing here is real execution evidence."""
import ast
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app import db, repair
from app.pipeline.contracts import Budget, RuleContract
from app.pipeline.intelligence import GoogleGeminiGateway
from app.pipeline.mutation import generate_mutants
from app.pipeline.rule_contracts import CONTRACT, evaluate, expected_output, parse_inputs
from app.schemas import ExecResult
from tests.pipeline.test_core_integration import candidate_source
from tests.test_pipeline_runtime import CASES, RULE, api, create, gemini, wait  # noqa: F401 - fixtures
from tests.test_v2_projects import new_project
from tests.conftest import approval

GOOD, BAD = candidate_source(30), candidate_source(90)
PENALTY = {"type": "conditional_amount", "output": "penalty", "then": "500.00", "otherwise": "0.00",
           "when": [{"field": "days", "op": ">", "value": "30"}, {"field": "balance", "op": ">", "value": "0"}]}


def sha(client, rid):
    return client.get(f"/api/runs/{rid}/evidence").json()["candidate_sha256"]


class Repairer:
    """Fake Gemini client: returns whatever the test sets; never real Gemini output."""
    def __init__(self, monkeypatch, candidate=GOOD):
        self.candidate, self.error, self.prompts = candidate, None, []
        self.models = SimpleNamespace(generate_content=self._generate)
        monkeypatch.setattr(repair, "gateway_factory", lambda: GoogleGeminiGateway(
            model="fake-model", client=self, attempts=1))

    def _generate(self, **kw):
        self.prompts.append(kw["contents"])
        if self.error:
            raise self.error
        return SimpleNamespace(usage_metadata=None,
                               text=json.dumps({"candidate": self.candidate, "reason": "Synthetic fix."}))


@pytest.fixture
def mismatched(api):
    """A completed mock run whose candidate differs from the mock COBOL on the 60-day case."""
    run = wait(api, create(api, python_source=BAD, business_rules=[RULE])["id"])
    assert run["evidence"]["verification"]["mismatched"] == 1
    return run["id"]


def propose(api, rid):
    return api.post(f"/api/runs/{rid}/repair-proposals", json={"expected_candidate_sha256": sha(api, rid)})


def code(response):
    return response.json()["detail"]["code"]


# ---------- decisions are bound to what was reviewed ----------

def test_stale_review_and_edit_are_refused(client):
    rid = client.post("/api/runs", json={"name": "n", "cobol_source": "X", "python_source": "a=1\n"}).json()["id"]
    seen = sha(client, rid)
    client.patch(f"/api/runs/{rid}", json={"python_source": "a=2\n"})
    r = client.post(f"/api/runs/{rid}/reviews",
                    json={"reviewer": "r", "decision": "reject", "expected_candidate_sha256": seen})
    assert r.status_code == 409 and r.json()["detail"].startswith("stale")
    r = client.post(f"/api/runs/{rid}/candidate",
                    json={"python_source": "a=3\n", "editor": "e", "expected_candidate_sha256": seen})
    assert r.status_code == 409
    assert client.get(f"/api/runs/{rid}").json()["python_source"] == "a=2\n"


def test_approval_is_not_current_after_the_candidate_is_replaced_with_reports(api, docker_mode):
    rid = wait(api, create(api)["id"])["id"]
    approved = api.post(f"/api/runs/{rid}/reviews", json={"reviewer": "r", "decision": "approve",
                                                          "expected_candidate_sha256": sha(api, rid)}).json()
    assert approved["candidate_sha256"] == sha(api, rid) and approved["candidate_version"] == 1
    assert api.get(f"/api/runs/{rid}/export").json()["latest_human_decision"] == "approve"
    # candidate and a report in one PATCH: v1 kept the old approval current here
    api.patch(f"/api/runs/{rid}", json={"python_source": "other = 1\n", "evidence": {"note": "legacy"}})
    export = api.get(f"/api/runs/{rid}/export").json()
    assert export["latest_human_decision"] is None
    assert [r["decision"] for r in export["reviews"]] == ["approve", "needs_changes"]  # kept, then retired
    assert export["reviews"][-1]["target"] == "system:inputs-changed"


def test_edit_and_repair_keep_the_version_history(api, mismatched):
    api.post(f"/api/runs/{mismatched}/candidate", json={"python_source": GOOD, "editor": "e"})
    wait(api, mismatched)
    versions = api.get(f"/api/runs/{mismatched}/versions").json()
    assert [v["origin"] for v in versions["versions"]] == ["supplied", "edit"]
    assert versions["versions"][0]["python_source"] == BAD and versions["current_version"] == 2


# ---------- executable contracts ----------

@pytest.mark.parametrize("contract", [
    {"type": "python", "code": "1"},
    {"type": "conditional_amount", "output": "penalty", "then": 500.0, "when": PENALTY["when"]},
    {"type": "conditional_amount", "output": "penalty", "then": "1e9", "when": PENALTY["when"]},
    {**PENALTY, "extra": "x"},
    {"type": "range_rejection", "field": "rate"},
    {"type": "range_rejection", "field": "rate", "min": "5", "max": "1"},
    {"type": "rounded_product", "output": "interest", "factors": ["balance"], "divisor": "0",
     "rounding": "ROUND_HALF_UP"},
])
def test_malformed_contracts_are_invalid(contract):
    with pytest.raises(ValidationError):
        CONTRACT.validate_python(contract, strict=False)


def test_contract_arithmetic_is_decimal():
    contract = CONTRACT.validate_python({"type": "rounded_product", "output": "interest",
                                         "factors": ["balance", "rate"], "divisor": "100",
                                         "rounding": "ROUND_HALF_UP"}, strict=False)
    [record] = parse_inputs("L1|100.10|5.00|0\nEND\n")
    assert str(expected_output(contract, record)["interest"]) == "5.01"
    assert str(expected_output(contract.model_copy(update={"rounding": "ROUND_DOWN"}), record)["interest"]) == "5.00"
    [huge] = parse_inputs("L1|999999999.99|100.00|0\nEND\n")
    with pytest.raises(OverflowError):
        expected_output(contract.model_copy(update={"divisor": "1"}), huge)
    assert parse_inputs("L1|-1.00|5.00|0\nEND\n")[0]["balance"] < 0
    for bad in ("L1|1.001|5|0\nEND\n", "L1|abc|5|0\nEND\n", "L1|1|5|1.5\nEND\n", "L1|1|5|0\n"):
        assert parse_inputs(bad) is None


def test_unusable_output_is_unsupported_not_satisfied():
    contract = CONTRACT.validate_python(PENALTY, strict=False)
    broken = ExecResult(test_case_id="c", status="ok", exit_code=0, stdout="nonsense", execution_mode="mock")
    result = evaluate(contract, [("c", "L1|1.00|5.00|60\nEND\n", broken)])
    assert result == {"records_checked": 0, "violating_cases": [], "unsupported_cases": ["c"]}


def submit(api, rid, contract=PENALTY, rule="R-PENALTY"):
    return api.post(f"/api/runs/{rid}/rules/{rule}/contract", json={"reviewer": "asha", "contract": contract})


def test_reviewed_contract_is_checked_against_recorded_outputs(api):
    rid = wait(api, create(api, python_source=BAD, business_rules=[RULE])["id"])["id"]
    api.patch(f"/api/runs/{rid}", json={"business_rules": [
        RULE, {"id": "R-LOST", "description": "no such line", "cobol_lines": [99]}]})
    rules = {r["rule_id"]: r for r in api.get(f"/api/runs/{rid}/rules").json()["rules"]}
    assert rules["R-PENALTY"]["verification_status"] == "no_contract"
    assert rules["R-LOST"]["reference_status"] == "invalid_or_missing" and rules["R-LOST"]["source_refs"] == []

    view = submit(api, rid).json()
    assert view["verification_status"] == "candidate_violates_contract" and view["execution_mode"] == "mock"
    assert view["evaluation"]["reference"]["violating_cases"] == []
    assert view["evaluation"]["candidate"]["violating_cases"] == ["I60"]
    wrong = {**PENALTY, "when": [{"field": "days", "op": ">", "value": "60"}]}
    assert submit(api, rid, wrong).json()["verification_status"] == "reference_contradicts_contract"
    assert submit(api, rid, {"type": "eval"}).status_code == 422
    assert code(submit(api, rid, rule="R-NONE")) == "rule_not_found"


def test_model_suggestions_are_validated_and_not_trusted(api, mismatched, monkeypatch):
    client = Repairer(monkeypatch)
    client.models = SimpleNamespace(generate_content=lambda **kw: SimpleNamespace(usage_metadata=None, text=json.dumps(
        {"proposals": [{"rule_id": "R-PENALTY", "contract_json": json.dumps(PENALTY)},
                       {"rule_id": "R-PENALTY", "contract_json": "__import__('os')"},
                       {"rule_id": "R-INVENTED", "contract_json": json.dumps(PENALTY)}]})))
    out = api.post(f"/api/runs/{mismatched}/contract-proposals").json()
    assert out["trusted"] is False and len(out["proposals"]) == 1 and len(out["rejected"]) == 2
    [rule] = api.get(f"/api/runs/{mismatched}/rules").json()["rules"]
    assert rule["contract"] is None


# ---------- test proposals ----------

def test_proposals_separate_inputs_from_expectations(api, mismatched):
    before = api.get(f"/api/runs/{mismatched}/test-proposals").json()
    assert before["proposals"] and all(p["expected"] is None and p["status"] == "not_run"
                                       and p["expected_source"] == "original_cobol_execution_required"
                                       for p in before["proposals"])
    submit(api, mismatched)
    after = api.get(f"/api/runs/{mismatched}/test-proposals").json()["proposals"]
    by_day = {p["test_case"]["stdin"].split("|")[3].split()[0]: p for p in after
              if p["expected_source"] == "reviewed_contract"}
    assert by_day["30"]["expected"]["penalty"] == "0.00" and by_day["31"]["expected"]["penalty"] == "500.00"
    assert len({p["test_case"]["stdin"] for p in after}) == len(after) <= 30
    assert not {p["test_case"]["stdin"] for p in after} & {c["stdin"] for c in CASES}
    adopted = [p["test_case"] for p in after[:2]]
    r = api.patch(f"/api/runs/{mismatched}", json={"test_cases": CASES + adopted})
    assert r.status_code == 200 and wait(api, mismatched)["status"] == "completed"


# ---------- repair ----------

def test_repair_is_proposed_then_applied_by_a_person_and_reverified(api, mismatched, monkeypatch):
    client = Repairer(monkeypatch)
    approve = api.post(f"/api/runs/{mismatched}/reviews", json=approval(api, mismatched))
    assert approve.status_code == 409  # a mismatch can be repaired or rejected, never approved
    r = propose(api, mismatched)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["status"] == "proposed" and p["attempt"] == 1 and p["mismatched_before"] == 1
    assert "-    return 500 if days > 90" in p["diff"] and p["verification_after"] is None
    assert api.get(f"/api/runs/{mismatched}").json()["python_source"] == BAD  # nothing changed yet
    assert "I60" in client.prompts[0]

    applied = api.post(f"/api/runs/{mismatched}/repair-proposals/{p['id']}/apply",
                       json={"editor": "asha", "expected_candidate_sha256": p["base_sha256"]})
    assert applied.status_code == 200 and applied.json()["reverification"] == "queued"
    export = api.get(f"/api/runs/{mismatched}/export").json()
    assert export["latest_human_decision"] != "approve"
    wait(api, mismatched)
    [done] = api.get(f"/api/runs/{mismatched}/repair-proposals").json()
    assert done["verification_after"] == {"status": "executed", "execution_mode": "mock", "total": 2,
                                          "matched": 2, "mismatched": 0, "errored": 0}
    again = api.post(f"/api/runs/{mismatched}/repair-proposals/{p['id']}/apply",
                     json={"editor": "asha", "expected_candidate_sha256": sha(api, mismatched)})
    assert code(again) == "proposal_not_open"
    assert code(propose(api, mismatched)) == "no_mismatch"


def test_stale_proposal_cannot_be_applied(api, mismatched, monkeypatch):
    Repairer(monkeypatch)
    p = propose(api, mismatched).json()
    api.patch(f"/api/runs/{mismatched}", json={"test_cases": CASES[1:]})
    wait(api, mismatched)
    r = api.post(f"/api/runs/{mismatched}/repair-proposals/{p['id']}/apply",
                 json={"editor": "a", "expected_candidate_sha256": p["base_sha256"]})
    assert code(r) == "stale_proposal"
    assert api.get(f"/api/runs/{mismatched}/repair-proposals").json()[0]["status"] == "stale"
    wrong = api.post(f"/api/runs/{mismatched}/repair-proposals", json={"expected_candidate_sha256": "0" * 64})
    assert code(wrong) == "stale_candidate"


@pytest.mark.parametrize("candidate, error", [
    ("def (:", "candidate_syntax"),
    ("import os\nprint('x')\n", "candidate_protocol"),
    (BAD, "no_change"),
    (GOOD + "".join(f"x{i} = {i}\n" for i in range(40)), "unrelated_changes"),
])
def test_invalid_repairs_are_recorded_as_failed(api, mismatched, monkeypatch, candidate, error):
    Repairer(monkeypatch, candidate)
    r = propose(api, mismatched)
    assert r.status_code == 502 and r.json()["detail"]["error"] == error
    [row] = api.get(f"/api/runs/{mismatched}/repair-proposals").json()
    assert row["status"] == "failed" and row["error_code"] == error and row["proposed_source"] is None


def test_attempts_are_bounded_and_provider_errors_are_sanitized(api, mismatched, monkeypatch):
    client = Repairer(monkeypatch)
    client.error = TimeoutError("secret-key-123 and source text")
    for _ in range(2):
        r = propose(api, mismatched)
        assert r.status_code == 502 and r.json()["detail"]["error"] == "transient"
        assert "secret-key-123" not in r.text
    client.error = None
    r = propose(api, mismatched)
    assert r.status_code == 409 and code(r) == "attempts_exhausted" and len(client.prompts) == 2
    assert "secret-key-123" not in api.get(f"/api/runs/{mismatched}/export").text


def test_quota_is_reported(api, mismatched, monkeypatch):
    client = Repairer(monkeypatch)
    client.error = type("Quota", (Exception,), {"code": 429})()
    assert propose(api, mismatched).json()["detail"]["error"] == "quota"


def test_unconfigured_gemini_uses_no_attempt(api, mismatched):
    r = propose(api, mismatched)
    assert r.status_code == 503 and code(r) == "gemini_unavailable"
    assert api.get(f"/api/runs/{mismatched}/repair-proposals").json() == []


def test_interrupted_and_concurrent_repairs(api, mismatched, monkeypatch):
    Repairer(monkeypatch)
    with db.connect() as c:
        c.execute("INSERT INTO repair_proposals (run_id, base_sha256, suite_sha256, attempt, status, created_at) "
                  "VALUES (?, 'x', 'y', 1, 'generating', 't')", (mismatched,))
    assert code(propose(api, mismatched)) == "repair_in_progress"
    db.init_db()  # a restart
    assert api.get(f"/api/runs/{mismatched}/repair-proposals").json()[0]["error_code"] == "interrupted"
    assert propose(api, mismatched).status_code == 201


def test_rejected_proposal_stays_rejected(api, mismatched, monkeypatch):
    Repairer(monkeypatch)
    p = propose(api, mismatched).json()
    url = f"/api/runs/{mismatched}/repair-proposals/{p['id']}"
    assert api.post(url + "/reject", json={"editor": "a"}).json()["status"] == "rejected"
    r = api.post(url + "/apply", json={"editor": "a", "expected_candidate_sha256": p["base_sha256"]})
    assert code(r) == "proposal_not_open"


# ---------- export ----------

def test_export_of_a_project_run_is_traceable(api):
    pid, sid = new_project(api)
    rid = wait(api, create(api, cobol_source=None, project_id=pid, snapshot_id=sid,
                           module_path="LOANMAIN.cbl")["id"])["id"]
    export = api.get(f"/api/runs/{rid}/export").json()
    p = export["provenance"]
    counts = p["execution"]["verification"]  # includes any generated cases
    assert p["execution"]["status"] == "mock" and counts["matched"] == counts["total"] >= 2
    assert p["project"]["snapshot_id"] == sid and export["run"]["candidate_version"] == 1
    assert p["candidate_versions"][0]["candidate_sha256"] == p["candidate_sha256"]
    assert p["gemini"]["token_usage"] is None
    assert p["rules"][0]["source_refs"] == [{"path": "LOANMAIN.cbl", "start_line": 1, "end_line": 1}]


# ---------- extended mutation operators (opt-in) ----------

def mapped_rules():
    lines = GOOD.splitlines()
    anchors = tuple(i for i, line in enumerate(lines, 1)
                    if any(t in line for t in ("interest = ", "total = ", "fee = ", 'if line == "END"')))
    return [RuleContract(id="R", description="money", cobol_lines=(1,), python_lines=anchors,
                         condition="c", expected_behavior="b")]


def test_extended_operators_keep_the_v1_plans_first_and_unchanged():
    base = generate_mutants(GOOD, mapped_rules(), budget=Budget())
    extended = generate_mutants(GOOD, mapped_rules(), budget=Budget(), extended=True)
    assert extended[:len(base)] == base
    added = extended[len(base):]
    assert {"arithmetic_operator", "rounding_mode"} <= {p.operator for p in added}
    assert len({p.id for p in extended}) == len(extended) and all(ast.parse(p.source) for p in extended)
    assert extended == generate_mutants(GOOD, mapped_rules(), budget=Budget(), extended=True)
    assert len(generate_mutants(GOOD, mapped_rules(), budget=Budget(max_mutants=3), extended=True)) == 3


def test_boolean_operator_mutation():
    source = "def f(a, b):\n    if a > 0 and b > 0:\n        return 1\n    return 0\n"
    rule = [RuleContract(id="R", description="d", cobol_lines=(1,), python_lines=(2,),
                         condition="c", expected_behavior="b")]
    plans = generate_mutants(source, rule, budget=Budget(), extended=True)
    [plan] = [p for p in plans if p.operator == "boolean_operator"]
    assert "a > 0 or b > 0" in plan.source


@pytest.mark.parametrize("flag, expected", [(None, False), ("1", True)])
def test_extended_operators_are_opt_in_in_the_pipeline(api, monkeypatch, flag, expected):
    if flag:
        monkeypatch.setenv("VERISHIFT_EXTENDED_MUTATIONS", flag)
    run = wait(api, create(api, python_source=GOOD, business_rules=[RULE])["id"])
    operators = {m["operator"] for m in run["evidence"]["mutation"]["mutants"]}
    accounted = any("Mutation accounting" in note for note in run["evidence"]["limitations"])
    assert ("rounding_mode" in operators) is expected and accounted is expected
