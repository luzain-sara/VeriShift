"""Bounded, version-bound repair proposals. A proposal never changes the run by itself and is
never marked verified: a person applies it, and the pipeline then verifies the new version."""
import difflib
import json
from typing import Optional

from fastapi import HTTPException

from . import bundle, usage_store, db, governance
from .encodable import has_unencodable
from .errors import api_error
from .pipeline import usage
from .pipeline.review import observed_execution
from .pipeline.verification import without_ambiguous_matches
from .pipeline.contracts import Budget, BudgetExceeded, protocol_for
from .pipeline.intelligence import GoogleGeminiGateway, IntelligenceError, suggest_repair
from .pipeline.localize import differential_failures
from .pipeline.orchestration import _rules
from .pipeline_runtime.limits import budget_settings, gateway_settings
from .provenance import extracted_view, rules_view, current_evidence, observed_mode
from .routers import runs

MAX_EVIDENCE_CASES = 10
MAX_OUTPUT_CHARS = 2000


def gateway_factory():
    """Replaced by tests. Creating the gateway makes no request."""
    return GoogleGeminiGateway(**gateway_settings())


def open_gateway():
    try:
        return gateway_factory()
    except IntelligenceError as e:
        raise api_error(503, "gemini_unavailable", "Gemini is not configured on this backend", error=e.code)


def close_gateway(gateway) -> None:
    close = getattr(gateway, "close", None)
    if close:
        close()


def _clip(text: str) -> str:
    return text if len(text) <= MAX_OUTPUT_CHARS else text[:MAX_OUTPUT_CHARS] + "[cut]"


def _too_broad(old: str, new: str) -> bool:
    """A repair edits the candidate; a mostly rewritten program is not a repair."""
    before, after = old.splitlines(), new.splitlines()
    kept = sum(block.size for block in difflib.SequenceMatcher(a=before, b=after, autojunk=False).get_matching_blocks())
    changed = max(len(before), len(after)) - kept
    return changed > max(20, len(before) // 2)


def view(conn, row: dict, run: dict) -> dict:
    result = dict(row)
    result["uncertainties"] = json.loads(row["uncertainties"]) if row["uncertainties"] else []
    result["context"] = json.loads(row["context"]) if row.get("context") else None
    result["diff"] = None
    base = conn.execute("SELECT python_source FROM target_versions WHERE run_id = ? AND candidate_sha256 = ? "
                        "ORDER BY version DESC LIMIT 1", (run["id"], row["base_sha256"])).fetchone()
    old = base["python_source"] if base else (
        run["python_source"] if governance.sha(run["python_source"]) == row["base_sha256"] else None)
    if old is not None and row["proposed_source"] is not None:
        result["diff"] = "".join(difflib.unified_diff(
            old.splitlines(True), row["proposed_source"].splitlines(True), "current", "proposed"))
    after = None
    if row["status"] == "applied":
        if governance.sha(run["python_source"]) != row["proposed_sha256"]:
            after = {"status": "superseded"}
        else:
            evidence = current_evidence(run)
            if evidence is None:
                after = {"status": "pending"}
            else:
                report = without_ambiguous_matches(evidence.verification)[0]
                coverage = observed_execution(report)["coverage"]
                status = {"none": "not_executed", "partial": "incomplete", "complete": "executed"}[coverage]
                after = {"status": status, "execution_mode": observed_mode(run, evidence), "total": report.total,
                         "matched": report.matched, "mismatched": report.mismatched, "errored": report.errored}
    result["verification_after"] = after
    return result


def _proposal(conn, run_id: int, proposal_id: int) -> dict:
    row = conn.execute("SELECT * FROM repair_proposals WHERE id = ? AND run_id = ?", (proposal_id, run_id)).fetchone()
    if row is None:
        raise api_error(404, "proposal_not_found", "no such repair proposal for this run")
    return dict(row)


def list_proposals(run_id: int) -> list[dict]:
    with db.connect() as c:
        run = runs.get_run_v2(c, run_id)
        rows = c.execute("SELECT * FROM repair_proposals WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        return [view(c, dict(r), run) for r in rows]


def _reserve_attempt(run_id: int, expected_sha: str, model: Optional[str], limit: int):
    """Check every precondition and record the attempt in one transaction."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run = runs.get_run_v2(c, run_id)
        if run["status"] not in ("completed", "failed"):
            raise api_error(409, "run_not_ready", f"the run is {run['status']}; wait for verification to finish")
        current = governance.sha(run["python_source"])
        if current is None or current != expected_sha:
            raise api_error(409, "stale_candidate", "the candidate changed since it was read; reload the run")
        evidence = current_evidence(run)
        if evidence is None:
            raise api_error(409, "stale_evidence", "there is no current execution evidence for this candidate")
        failing = [case for case in evidence.verification.cases if case.verdict in ("mismatch", "python_error")]
        if not failing:
            raise api_error(409, "no_mismatch", "the current evidence shows no candidate failure to repair")
        if c.execute("SELECT 1 FROM repair_proposals WHERE run_id = ? AND status = 'generating'", (run_id,)).fetchone():
            raise api_error(409, "repair_in_progress", "a repair is already being generated for this run")
        used = c.execute("SELECT count(*) FROM repair_proposals WHERE run_id = ? AND base_sha256 = ?",
                         (run_id, current)).fetchone()[0]
        if used >= limit:
            raise api_error(409, "attempts_exhausted", f"all {limit} repair attempts for this candidate are used",
                            attempts=used)
        cur = c.execute(
            "INSERT INTO repair_proposals (run_id, snapshot_id, base_version, base_sha256, suite_sha256, attempt, "
            "status, mismatched_before, execution_mode_before, model, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'generating', ?, ?, ?, ?)",
            (run_id, run["snapshot_id"], run["candidate_version"], current, governance.suite_sha(run["test_cases"]),
             used + 1, len(failing), observed_mode(run, evidence), model, db.now()))
        return run, failing, cur.lastrowid


def _fail(proposal_id: int, error_code: str) -> None:
    with db.connect() as c:  # a cancelled attempt stays cancelled
        c.execute("UPDATE repair_proposals SET status = 'failed', error_code = ? "
                  "WHERE id = ? AND status = 'generating'", (error_code, proposal_id))


def create(run_id: int, expected_sha: str, background=None) -> dict:
    """Reserve an attempt and generate it, now or (with BackgroundTasks) after the response."""
    gateway = open_gateway()  # an unconfigured backend consumes no attempt
    try:
        budget = Budget(**budget_settings())
        run, failing, proposal_id = _reserve_attempt(run_id, expected_sha, getattr(gateway, "model", None),
                                                     budget.max_repairs)
    except BaseException:
        close_gateway(gateway)
        raise
    work = (run_id, expected_sha, gateway, budget, run, failing, proposal_id)
    if background is None:
        try:
            return _generate(*work)
        except HTTPException:
            raise  # the outcome is already on the proposal row
        except Exception as e:  # noqa: BLE001 - never leave a row 'generating': it would block new repairs
            _fail(proposal_id, type(e).__name__)
            raise api_error(502, "repair_failed", "no repair proposal was produced", proposal_id=proposal_id)
    background.add_task(_generate_quietly, *work)
    with db.connect() as c:
        return view(c, _proposal(c, run_id, proposal_id), runs.get_run_v2(c, run_id))


def _context(run: dict, failing: list) -> dict:
    """What a repair is based on, linked to source lines. Recorded so a reviewer can see it."""
    with db.connect() as c:
        extracted = extracted_view(c, run)["rules"]
        reviewed = rules_view(c, run)
    violations = [{"rule_id": rule["id"], "cobol_lines": rule["lines"], "provenance": contract["provenance"],
                   "contract": contract["contract"],
                   "cases": contract["evaluation"]["candidate"]["violating_cases"][:10]}
                  for rule in extracted for contract in rule["contracts"]
                  if contract["verification_status"] == "candidate_violates_contract"]
    violations += [{"rule_id": v["rule_id"], "cobol_lines": v["cobol_lines"], "provenance": "human_reviewed",
                    "contract": v["contract"]["contract"],
                    "cases": v["evaluation"]["candidate"]["violating_cases"][:10]}
                   for v in reviewed if v["verification_status"] == "candidate_violates_contract"]
    evidence = current_evidence(run)
    mutants = [] if evidence is None or evidence.mutation is None else [
        {"id": m.id, "line": m.line, "description": m.description, "rule_ids": list(m.rule_ids)}
        for m in evidence.mutation.mutants if m.status == "survived"]
    return {"failing_case_ids": [f.test_case_id for f in failing[:MAX_EVIDENCE_CASES]],
            "differential_failures": differential_failures(run["cobol_source"], failing[:MAX_EVIDENCE_CASES]),
            "contract_violations": violations[:10], "surviving_mutants": mutants[:10],
            "remaining_gaps": [] if evidence is None else list(evidence.limitations)[:10]}


def _generate_quietly(*work) -> None:
    try:
        _generate(*work)
    except HTTPException:
        pass  # the outcome is recorded on the proposal row, which the client polls
    except Exception as e:  # noqa: BLE001 - never leave a row 'generating': it would block new repairs
        _fail(work[-1], type(e).__name__)


def _generate(run_id, expected_sha, gateway, budget, run, failing, proposal_id) -> dict:
    try:
        stdin = {c["id"]: c.get("stdin", "") for c in run["test_cases"] or []}
        evidence = {"failing_cases": [
            {"test_case_id": f.test_case_id, "stdin": _clip(stdin.get(f.test_case_id, "")),
             "cobol_stdout": _clip(f.cobol.stdout), "python_stdout": _clip(f.python.stdout),
             "python_stderr": _clip(f.python.stderr)} for f in failing[:MAX_EVIDENCE_CASES]]}
        context = _context(run, failing)
        evidence |= {k: context[k] for k in ("differential_failures", "contract_violations", "surviving_mutants",
                                             "remaining_gaps")}
        with db.connect() as c:
            c.execute("UPDATE repair_proposals SET context = ? WHERE id = ?", (json.dumps(context), proposal_id))
        try:
            candidate = run["python_source"]
            with usage.collect() as calls:
                try:
                    suggestion = suggest_repair(run["cobol_source"], candidate, evidence,
                                                protocol_for(run["cobol_source"]),
                                                _rules(run["business_rules"], run["cobol_source"], candidate),
                                                gemini=gateway, budget=budget)
                finally:
                    usage_store.save(run_id, candidate, calls)
                    if calls:  # a fallback model may have been used: record it, not the configured one
                        with db.connect() as c:
                            c.execute("UPDATE repair_proposals SET model = ? WHERE id = ?",
                                      (calls[-1]["requested_model"], proposal_id))
        except BudgetExceeded:
            _fail(proposal_id, "budget_exhausted")
            raise api_error(422, "budget_exceeded", "the repair budget is exhausted", proposal_id=proposal_id)
        except IntelligenceError as e:
            _fail(proposal_id, e.code)
            code = "budget_exceeded" if e.code == "input_budget" else "gemini_failed"
            raise api_error(422 if e.code == "input_budget" else 502, code, "no repair proposal was produced",
                            error=e.code, proposal_id=proposal_id)
        except Exception as e:  # noqa: BLE001 - type only: messages can contain source or secrets
            _fail(proposal_id, type(e).__name__)
            raise api_error(502, "repair_failed", "no repair proposal was produced", proposal_id=proposal_id)
    finally:
        close_gateway(gateway)

    problem = ("unusable_text" if has_unencodable([suggestion.candidate, suggestion.reason,
                                                     list(suggestion.uncertainties)])
               else "no_change" if suggestion.candidate == candidate
               else "module_layout_changed" if bundle.layout(suggestion.candidate) != bundle.layout(candidate)
               else "unrelated_changes" if _too_broad(candidate, suggestion.candidate) else None)
    if problem:
        _fail(proposal_id, problem)
        raise api_error(502, "invalid_proposal", "the suggested repair was refused", error=problem,
                        proposal_id=proposal_id)
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        now = runs.get_run_v2(c, run_id)
        stale = (governance.sha(now["python_source"]) != expected_sha
                 or governance.suite_sha(now["test_cases"]) != governance.suite_sha(run["test_cases"]))
        if _proposal(c, run_id, proposal_id)["status"] != "generating":
            raise api_error(409, "repair_cancelled", "the repair was cancelled; its suggestion was discarded",
                            proposal_id=proposal_id)
        c.execute("UPDATE repair_proposals SET status = ?, proposed_source = ?, proposed_sha256 = ?, reason = ?, "
                  "uncertainties = ? WHERE id = ?",
                  ("stale" if stale else "proposed", suggestion.candidate, governance.sha(suggestion.candidate),
                   suggestion.reason[:2000], json.dumps(list(suggestion.uncertainties)), proposal_id))
        result = view(c, _proposal(c, run_id, proposal_id), now)
    if stale:
        raise api_error(409, "stale_candidate", "the run changed while the repair was generated",
                        proposal_id=proposal_id)
    return result


def apply(run_id: int, proposal_id: int, editor: str, expected_sha: str, comment: str) -> dict:
    """The human decision: make the proposal the new candidate version, unverified."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run = runs.get_run_v2(c, run_id)
        row = _proposal(c, run_id, proposal_id)
        if row["status"] != "proposed":
            raise api_error(409, "proposal_not_open", f"the proposal is {row['status']}")
        if run["status"] == "running":
            raise api_error(409, "run_not_ready", "cannot change the candidate while the run is running")
        if governance.sha(run["python_source"]) != expected_sha:
            raise api_error(409, "stale_candidate", "the candidate changed since it was read; reload the run")
        stale = row["base_sha256"] != expected_sha or row["suite_sha256"] != governance.suite_sha(run["test_cases"])
        if stale:
            c.execute("UPDATE repair_proposals SET status = 'stale' WHERE id = ?", (proposal_id,))
        else:
            runs._set(c, run_id, {"python_source": row["proposed_source"]}, origin="repair")
            runs._invalidate(c, run_id, f"Repair proposal {proposal_id} applied by {editor}; reverification required")
            governance.add_review(c, run_id, editor, "needs_changes",
                                  comment or f"Applied repair proposal {proposal_id}", "candidate")
            c.execute("UPDATE repair_proposals SET status = 'stale' WHERE run_id = ? AND status = 'proposed'",
                      (run_id,))
            c.execute("UPDATE repair_proposals SET status = 'applied', decided_by = ?, decided_at = ? WHERE id = ?",
                      (editor, db.now(), proposal_id))
    if stale:
        raise api_error(409, "stale_proposal", "the proposal was made for another candidate or test suite")
    with db.connect() as c:
        return view(c, _proposal(c, run_id, proposal_id), runs.get_run_v2(c, run_id))


def cancel(run_id: int, proposal_id: int, editor: str) -> dict:
    """Stop waiting for a generating proposal. The Gemini request itself cannot be recalled; its
    answer is discarded and the attempt still counts."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run = runs.get_run_v2(c, run_id)
        if _proposal(c, run_id, proposal_id)["status"] != "generating":
            raise api_error(409, "proposal_not_open", "only a generating proposal can be cancelled")
        c.execute("UPDATE repair_proposals SET status = 'cancelled', decided_by = ?, decided_at = ? WHERE id = ?",
                  (editor, db.now(), proposal_id))
        return view(c, _proposal(c, run_id, proposal_id), run)


def reject(run_id: int, proposal_id: int, editor: str) -> dict:
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run = runs.get_run_v2(c, run_id)
        row = _proposal(c, run_id, proposal_id)
        if row["status"] != "proposed":
            raise api_error(409, "proposal_not_open", f"the proposal is {row['status']}")
        c.execute("UPDATE repair_proposals SET status = 'rejected', decided_by = ?, decided_at = ? WHERE id = ?",
                  (editor, db.now(), proposal_id))
        return view(c, _proposal(c, run_id, proposal_id), run)
