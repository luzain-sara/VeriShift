"""Read-only views that tie a run's rules and evidence to its snapshot and candidate."""
import json
from typing import Optional

from . import db, governance
from .pipeline.extraction import extract
from .pipeline.review import build_review_report, observed_execution
from .pipeline.verification import without_ambiguous_matches
from .pipeline.rule_contracts import CONTRACT, evaluate, rule_status
from .projects import store as project_store
from .projects.dependencies import resolve_module, source_refs
from .reports import EvidenceReport
from .schemas import Run


def current_evidence(run: dict) -> Optional[EvidenceReport]:
    """The stored evidence, only when it still belongs to this source, candidate and suite."""
    if run.get("evidence") is None or run["status"] == "running":
        return None
    try:
        if build_review_report(Run.model_validate(run), approval=False)["issues"]:
            return None
        evidence = EvidenceReport.model_validate(run["evidence"])
    except ValueError:
        return None
    return evidence if evidence.verification is not None else None


def observed_mode(run: dict, evidence: Optional[EvidenceReport]) -> Optional[str]:
    """The sandbox that actually ran something for this evidence, or None. Reports the server did not
    publish itself are claims, not observations."""
    if evidence is None or not governance.server_generated(run) or observed_execution(evidence.verification)["coverage"] == "none":
        return None
    return evidence.execution_mode


def verification_state(run: dict) -> str:
    """What the current evidence shows about this candidate, whatever anyone decided about it:
    unverified, unavailable (nothing ran), mock, unattested, failed (mismatch), inconclusive or verified."""
    # The seal is checked first: unsealed results are not counted as execution, which would read as "unavailable".
    if run.get("evidence") is not None and not governance.server_generated(run):
        return "unattested"  # uploaded or changed outside the pipeline, or stored before evidence was sealed
    execution = execution_summary(run)
    results = execution["verification"]
    if results is None:
        return "unverified"
    if execution["status"] == "not_run":
        return "unavailable"
    if execution["status"] == "mock":
        return "mock"
    if results["mismatched"]:
        return "failed"
    if (run["status"] != "completed" or execution["coverage"] != "complete" or results["errored"]
            or not results["total"]):
        return "inconclusive"
    return "verified"


def reviewed_contracts(conn, run: dict) -> dict[str, dict]:
    """Newest human-reviewed contract per rule, only for this exact COBOL source."""
    rows = conn.execute("SELECT * FROM rule_contracts WHERE run_id = ? AND cobol_sha256 = ? "
                        "AND provenance = 'human_reviewed' ORDER BY id",
                        (run["id"], governance.sha(run["cobol_source"])))
    return {r["rule_id"]: dict(r) | {"contract": json.loads(r["contract"])} for r in rows}


def rules_view(conn, run: dict) -> list[dict]:
    contracts = reviewed_contracts(conn, run)
    evidence = current_evidence(run)
    stdin = {c["id"]: c.get("stdin", "") for c in run.get("test_cases") or []}
    total_lines = len(run["cobol_source"].splitlines())
    views = []
    for rule in run.get("business_rules") or []:
        identifier = rule.get("id") if isinstance(rule.get("id"), str) else None  # legacy rules are free-form
        lines = rule.get("cobol_lines")
        valid = (isinstance(lines, list) and bool(lines)
                 and all(type(n) is int and 1 <= n <= total_lines for n in lines))
        refs = source_refs(run.get("source_map"), lines) if valid else []
        view = {"rule_id": identifier, "description": rule.get("description"),
                "condition": rule.get("condition"), "expected_behavior": rule.get("expected_behavior"),
                "cobol_lines": lines if valid else None,
                "reference_status": "valid" if valid else "invalid_or_missing",
                "source_refs": refs, "snapshot_id": run.get("snapshot_id"),
                "cobol_sha256": governance.sha(run["cobol_source"]),
                "extraction": "unreviewed_metadata", "uncertainties": rule.get("uncertainties") or [],
                "contract": None, "verification_status": "no_contract", "evaluation": None,
                "execution_mode": None}
        stored = contracts.get(identifier)
        if stored:
            view["contract"] = {k: stored[k] for k in ("contract", "provenance", "reviewer", "created_at")}
            view["verification_status"] = "not_run"
            if evidence is not None:
                contract = CONTRACT.validate_python(stored["contract"], strict=False)
                cases = evidence.verification.cases
                sides = {side: evaluate(contract, [(c.test_case_id, stdin.get(c.test_case_id, ""),
                                                    getattr(c, key)) for c in cases])
                         for side, key in (("reference", "cobol"), ("candidate", "python"))}
                view["evaluation"] = sides
                view["verification_status"] = rule_status(sides["reference"], sides["candidate"])
                view["execution_mode"] = observed_mode(run, evidence)
        views.append(view)
    return views


def extracted_view(conn, run: dict) -> dict:
    """Rules read from the source itself, with their contracts checked against recorded executions."""
    report = extract(run["cobol_source"])
    reviewed = reviewed_contracts(conn, run)
    evidence = current_evidence(run)
    stdin = {c["id"]: c.get("stdin", "") for c in run.get("test_cases") or []}

    def check(contract: dict) -> dict:
        if evidence is None:
            return {"verification_status": "not_run", "evaluation": None}
        parsed = CONTRACT.validate_python(contract, strict=False)
        sides = {side: evaluate(parsed, [(c.test_case_id, stdin.get(c.test_case_id, ""), getattr(c, key))
                                         for c in evidence.verification.cases])
                 for side, key in (("reference", "cobol"), ("candidate", "python"))}
        return {"verification_status": rule_status(sides["reference"], sides["candidate"]), "evaluation": sides}

    for rule in report["rules"]:
        rule["source_refs"] = source_refs(run.get("source_map"), rule["lines"])
        rule["contracts"] = [c | check(c["contract"]) for c in rule["contracts"]]
        stored = reviewed.get(rule["id"])
        if stored:
            rule["contracts"].append({k: stored[k] for k in ("contract", "provenance", "reviewer", "created_at")}
                                     | check(stored["contract"]))
    return report | {"cobol_sha256": governance.sha(run["cobol_source"]),
                     "execution_mode": observed_mode(run, evidence)}


def execution_summary(run: dict) -> dict:
    evidence = current_evidence(run)
    if evidence is None:
        return {"status": "not_run", "configured_mode": None, **observed_execution(None),
                "verification": None, "failing_cases": []}
    report = without_ambiguous_matches(evidence.verification)[0]
    # What a client sent stays listed, but none of it counts as executed.
    counts = observed_execution(report)
    if not governance.server_generated(run):
        counts |= {"coverage": "none", "cases_executed": 0}
    # not_run whenever no program ran, whatever sandbox was configured; the errors stay listed.
    return {"status": {"docker": "real_sandbox", "mock": "mock", None: "not_run"}[observed_mode(run, evidence)],
            "configured_mode": evidence.execution_mode, **counts,
            "verification": {"total": report.total, "matched": report.matched,
                             "mismatched": report.mismatched, "errored": report.errored},
            "failing_cases": [{"test_case_id": c.test_case_id, "verdict": c.verdict}
                              for c in report.cases if c.verdict != "match"]}


def build_provenance(conn, run: dict) -> dict:
    project = None
    if run.get("snapshot_id") is not None:
        snapshot = project_store.get_snapshot(conn, run["project_id"], run["snapshot_id"])
        resolved = resolve_module(project_store.file_contents(conn, snapshot["id"]), run["module_path"])
        project = {"project_id": run["project_id"], "snapshot_id": snapshot["id"],
                   "snapshot_digest": snapshot["digest"], "module_path": run["module_path"],
                   "files": project_store.file_records(conn, snapshot["id"]),
                   "origins": project_store.list_origins(conn, snapshot["id"]),
                   "used_files": resolved["used_files"], "dependency_notes": resolved["issues"],
                   "source_map": run.get("source_map")}
    versions = [dict(r) for r in conn.execute(
        "SELECT version, candidate_sha256, origin, created_at FROM target_versions WHERE run_id = ? "
        "ORDER BY version", (run["id"],))]
    repairs = [dict(r) for r in conn.execute(
        "SELECT id, attempt, status, base_version, base_sha256, proposed_sha256, reason, error_code, model, "
        "created_at, decided_by, decided_at FROM repair_proposals WHERE run_id = ? ORDER BY id", (run["id"],))]
    evidence = run.get("evidence") if isinstance(run.get("evidence"), dict) else {}
    return {
        "cobol_sha256": governance.sha(run["cobol_source"]),
        "candidate_sha256": governance.sha(run.get("python_source")),
        "candidate_version": run.get("candidate_version"),
        "suite_sha256": governance.suite_sha(run.get("test_cases")),
        "project": project,
        "candidate_versions": versions,
        "rules": rules_view(conn, run),
        "extraction": extracted_view(conn, run),
        "execution": execution_summary(run),
        "unsupported_constructs": run.get("unsupported_constructs") or [],
        "limitations": evidence.get("limitations") or [],
        "repair_proposals": repairs,
        "gemini": {"repair_models": sorted({r["model"] for r in repairs if r["model"]}),
                   "token_usage": None, "note": "Provider token usage and cost are not recorded."},
    }
