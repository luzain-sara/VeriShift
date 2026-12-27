"""v2 run routes: candidate versions, rule traceability and contracts, test and repair proposals."""
import json
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Path, Response
from pydantic import BaseModel, Field, ValidationError

from .. import checkpoints, db, governance, pipeline_hooks, repair
from ..errors import api_error
from ..pipeline.contracts import Budget, BudgetExceeded
from ..pipeline.extraction import extract
from ..pipeline.intelligence import IntelligenceError
from .. import usage_store
from ..pipeline import usage
from ..pipeline.contracts import is_loan_program
from ..pipeline.proposals import propose, propose_lines
from ..pipeline.rule_contracts import CONTRACT, suggest_contracts
from ..pipeline_runtime.limits import budget_settings
from ..provenance import current_evidence, extracted_view, observed_mode, reviewed_contracts, rules_view
from . import runs

router = APIRouter(prefix="/api/runs", tags=["run-insights"])
RunId = runs.RunId
ProposalId = Annotated[int, Path(ge=1, le=2**63 - 1)]


class ContractSubmission(BaseModel):
    reviewer: str = Field(..., min_length=1, max_length=100)
    contract: dict  # validated against the restricted vocabulary; see docs/v2/API_V2.md


class RepairRequest(BaseModel):
    expected_candidate_sha256: str = Field(..., min_length=64, max_length=64)
    background: bool = False  # true: answer 202 at once and poll the proposals


class RepairDecision(BaseModel):
    editor: str = Field(..., min_length=1, max_length=100)
    expected_candidate_sha256: str = Field(..., min_length=64, max_length=64)
    comment: str = Field(default="", max_length=2000)


class RepairRejection(BaseModel):
    editor: str = Field(..., min_length=1, max_length=100)


@router.get("/{run_id}/versions")
def list_versions(run_id: RunId):
    with db.connect() as c:
        run = runs.get_run_v2(c, run_id)
        rows = [dict(r) for r in c.execute(
            "SELECT version, candidate_sha256, origin, created_at, python_source FROM target_versions "
            "WHERE run_id = ? ORDER BY version", (run_id,))]
    return {"run_id": run_id, "current_version": run["candidate_version"],
            "current_candidate_sha256": governance.sha(run["python_source"]), "versions": rows}


class RestoreRequest(BaseModel):
    editor: str = Field(..., min_length=1, max_length=100)
    expected_candidate_sha256: str = Field(..., min_length=64, max_length=64)
    comment: str = Field(default="", max_length=2000)


@router.post("/{run_id}/versions/{version}/restore")
def restore_version(run_id: RunId, version: ProposalId, body: RestoreRequest, background: BackgroundTasks):
    """Make an earlier candidate current again, unverified, as a new version."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        untested = runs.awaiting_tests(runs._get(c, run_id))
        run = checkpoints.restore_in(c, run_id, version, body.editor, body.expected_candidate_sha256, body.comment)
    status = runs.keep_translated(run_id) if untested else pipeline_hooks.request_reverify(run_id, background)
    return {"run_id": run_id, "candidate_version": run["candidate_version"],
            "candidate_sha256": governance.sha(run["python_source"]), "reverification": status}


@router.get("/{run_id}/ai-usage")
def ai_usage(run_id: RunId, response: Response):
    """What each Gemini request for this run used. Values the provider did not report are null."""
    usage_store.replay()
    response.headers["X-AI-Usage-Status"] = usage_store.status(run_id)
    with db.connect() as c:
        runs.get_run_v2(c, run_id)
        return {"run_id": run_id, "calls": usage_store.listing(c, run_id)}


@router.get("/{run_id}/rules")
def list_rules(run_id: RunId):
    with db.connect() as c:
        run = runs.get_run_v2(c, run_id)
        return {"run_id": run_id, "rules": rules_view(c, run)}


@router.get("/{run_id}/extracted-rules")
def extracted_rules(run_id: RunId):
    """Rules parsed from the COBOL itself (no model). Unreviewed; see docs/v2/API_V2.md."""
    with db.connect() as c:
        run = runs.get_run_v2(c, run_id)
        return {"run_id": run_id, **extracted_view(c, run)}


@router.post("/{run_id}/rules/{rule_id}/contract", status_code=201)
def submit_contract(run_id: RunId, rule_id: str, body: ContractSubmission):
    """A person states what a rule requires. Append-only; the newest one applies."""
    try:
        contract = CONTRACT.validate_python(body.contract, strict=False)
    except ValidationError as e:
        raise api_error(422, "invalid_contract", "the contract is outside the supported vocabulary",
                        issues=[{"loc": [str(p) for p in i["loc"]], "message": i["msg"]} for i in e.errors()])
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run = runs.get_run_v2(c, run_id)
        listed = rule_id in [r.get("id") for r in run["business_rules"] or []]
        if not listed and rule_id not in [r["id"] for r in extract(run["cobol_source"])["rules"]]:
            raise api_error(404, "rule_not_found", "the run has no rule with this id")
        c.execute("INSERT INTO rule_contracts (run_id, rule_id, cobol_sha256, provenance, reviewer, contract, "
                  "created_at) VALUES (?, ?, ?, 'human_reviewed', ?, ?, ?)",
                  (run_id, rule_id, governance.sha(run["cobol_source"]), body.reviewer,
                   json.dumps(contract.model_dump(mode="json")), db.now()))
        if listed:
            return next(v for v in rules_view(c, run) if v["rule_id"] == rule_id)
        return next(r for r in extracted_view(c, run)["rules"] if r["id"] == rule_id)


@router.post("/{run_id}/contract-proposals")
def propose_contracts(run_id: RunId):
    """Ask Gemini to suggest contracts. Nothing is stored or trusted; submit one to use it."""
    with db.connect() as c:
        run = runs.get_run_v2(c, run_id)
    if not run["business_rules"]:
        raise api_error(409, "no_rules", "the run has no business rules yet")
    gateway = repair.open_gateway()
    try:
        with usage.collect() as calls:
            try:
                valid, rejected = suggest_contracts(run["cobol_source"], run["business_rules"], gemini=gateway,
                                                    budget=Budget(**budget_settings()))
            finally:
                usage_store.save(run_id, run["python_source"], calls)
    except BudgetExceeded:
        raise api_error(422, "budget_exceeded", "the request budget is exhausted")
    except IntelligenceError as e:
        raise api_error(422 if e.code == "input_budget" else 502,
                        "budget_exceeded" if e.code == "input_budget" else "gemini_failed",
                        "no contracts were proposed", error=e.code)
    finally:
        repair.close_gateway(gateway)
    return {"run_id": run_id, "provenance": "model_proposed", "trusted": False,
            "proposals": valid, "rejected": rejected}


@router.get("/{run_id}/test-proposals")
def test_proposals(run_id: RunId):
    """Inputs worth adding, with reasons. Not executed; add them with PATCH test_cases."""
    with db.connect() as c:
        run = runs.get_run_v2(c, run_id)
        contracts = {rule_id: CONTRACT.validate_python(row["contract"], strict=False)
                     for rule_id, row in reviewed_contracts(c, run).items()}
    evidence = current_evidence(run)
    mutants, mismatched = [], []
    if evidence is not None:
        mismatched = [case.test_case_id for case in evidence.verification.cases if case.verdict == "mismatch"]
        if evidence.mutation is not None:
            mutants = [m.model_dump(mode="json") for m in evidence.mutation.mutants if m.status == "survived"]
    derived = [(rule["id"], CONTRACT.validate_python(item["contract"], strict=False))
               for rule in extract(run["cobol_source"])["rules"] for item in rule["contracts"]]
    return {"run_id": run_id, "evidence_current": evidence is not None,
            "execution_mode": observed_mode(run, evidence),
            **(propose(run["test_cases"] or [], contracts, mutants, mismatched, derived)
               if is_loan_program(run["cobol_source"])
               else propose_lines(run["cobol_source"], run["test_cases"] or [], contracts, mutants))}


@router.get("/{run_id}/repair-proposals")
def list_repairs(run_id: RunId):
    return repair.list_proposals(run_id)


@router.post("/{run_id}/repair-proposals", status_code=201)
def create_repair(run_id: RunId, body: RepairRequest, background: BackgroundTasks, response: Response):
    if not body.background:
        return repair.create(run_id, body.expected_candidate_sha256)
    proposal = repair.create(run_id, body.expected_candidate_sha256, background)
    response.status_code = 202
    return proposal


@router.post("/{run_id}/repair-proposals/{proposal_id}/cancel")
def cancel_repair(run_id: RunId, proposal_id: ProposalId, body: RepairRejection):
    return repair.cancel(run_id, proposal_id, body.editor)


@router.post("/{run_id}/repair-proposals/{proposal_id}/apply")
def apply_repair(run_id: RunId, proposal_id: ProposalId, body: RepairDecision, background: BackgroundTasks):
    """Accept a proposal as a new, unverified candidate version and request reverification."""
    proposal = repair.apply(run_id, proposal_id, body.editor, body.expected_candidate_sha256, body.comment)
    return {"proposal": proposal, "reverification": pipeline_hooks.request_reverify(run_id, background)}


@router.post("/{run_id}/repair-proposals/{proposal_id}/reject")
def reject_repair(run_id: RunId, proposal_id: ProposalId, body: RepairRejection):
    return repair.reject(run_id, proposal_id, body.editor)
