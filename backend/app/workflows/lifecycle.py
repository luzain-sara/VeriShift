"""Comparison, repair and judgement of stored workflow runs. The verdicts come from
pipeline.workflow_parity and pipeline.workflow_repair; this module only chooses which recorded runs
they are given. Nothing here approves a candidate."""
import json
import logging
import threading

from .. import db
from ..errors import api_error
from ..pipeline import usage
from ..pipeline.contracts import Budget, BudgetExceeded
from ..pipeline.intelligence import IntelligenceError
from ..pipeline.workflow_contracts import (ScenarioParity, Scenario, WorkflowCandidate, WorkflowExecution,
                                           canonical_sha256)
from ..pipeline.workflow_parity import compare_executions
from ..pipeline.workflow_repair import evidence_for, judge, repair
from ..pipeline_runtime.limits import ConfigurationError, budget_settings
from . import execution, modernize, runner

log = logging.getLogger(__name__)
_repairing: set[int] = set()  # one backend process per database
_lock = threading.Lock()


def _load(conn, run_id: int, project_id: int | None = None) -> dict:
    run = runner.load(conn, run_id)
    if run is None or project_id not in (None, run["project_id"]):
        raise api_error(404, "workflow_run_not_found", "workflow run not found")
    return run


def _candidate(run: dict) -> WorkflowCandidate:
    return WorkflowCandidate.model_validate_json(json.dumps(run["candidate"]))


def _execution(run: dict) -> WorkflowExecution:
    return WorkflowExecution.model_validate_json(json.dumps(run["execution"]))


def _finished(run: dict) -> bool:
    return run["status"] not in ("queued", "running") and run["execution"] is not None


def _python(run: dict) -> WorkflowCandidate:
    if run["side"] != "python":
        raise api_error(422, "invalid_reference", "this run must be a run of the Python candidate")
    candidate = _candidate(run)
    if not candidate.modules:
        raise api_error(409, "candidate_not_ready", "that run has no Python candidate")
    if not _finished(run):
        raise api_error(409, "run_not_ready", f"run {run['id']} has no finished execution")
    return candidate


def _compare(run: dict, reference: dict) -> tuple[ScenarioParity, WorkflowExecution, WorkflowExecution]:
    """The COBOL execution depends on the plan, the COBOL sources and the scenario, never on a Python
    module. A reference made under another candidate hash is therefore usable only when all of those
    are the same as the compared run's; anything else is refused."""
    candidate = _python(run)
    if reference["side"] != "cobol":
        raise api_error(422, "invalid_reference", "the reference must be a COBOL run")
    if not _finished(reference):
        raise api_error(409, "run_not_ready", f"run {reference['id']} has no finished execution")
    differing = [k for k in ("snapshot_id", "scenario_sha256", "plan_sha256") if run[k] != reference[k]]
    cobol_of = [{p.program: (p.cobol_sha256, p.cobol_source) for p in c.programs}
                for c in (candidate, _candidate(reference))]
    if cobol_of[0] != cobol_of[1]:
        differing.append("cobol_sources")
    if differing:
        raise api_error(409, "incompatible_runs", "the two runs did not execute the same thing",
                        differing=differing)
    original, modern = _execution(reference), _execution(run)
    original = original.model_copy(update={"candidate_sha256": candidate.candidate_sha256})
    try:
        return (compare_executions(candidate, original, modern,
                                   absent_input=bool(run["scenario"].get("absent"))), original, modern)
    except ValueError as error:  # its messages name no source or data
        raise api_error(409, "incompatible_runs", str(error), differing=[])


def _mode(*executions: WorkflowExecution) -> str:
    return "docker" if all(s.execution_mode == "docker" for e in executions for s in e.steps) else "mock"


def parity(run_id: int, reference_run_id: int) -> dict:
    with db.connect() as c:
        run = _load(c, run_id)
        reference = _load(c, reference_run_id, run["project_id"])
    found, original, modern = _compare(run, reference)
    sides = [{s.step_id: {"status": s.status, "return_code": s.return_code} for s in e.steps}
             for e in (original, modern)]
    body = found.model_dump(mode="json")
    for step in body["steps"]:
        step["reference"], step["candidate"] = (side[step["step_id"]] for side in sides)
    return body | {"run_id": run_id, "reference_run_id": reference_run_id, "project_id": run["project_id"],
                   "snapshot_id": run["snapshot_id"], "scenario_sha256": run["scenario_sha256"],
                   "plan_sha256": run["plan_sha256"], "candidate_sha256": run["candidate_sha256"],
                   "reference_candidate_sha256": reference["candidate_sha256"],
                   "execution_mode": _mode(original, modern)}


def _attempts(conn, run: dict) -> int:
    """Repairs already made of this candidate: runs holding another candidate, parented on a run of it."""
    return conn.execute(
        "SELECT count(*) FROM workflow_runs child JOIN workflow_runs parent ON child.parent_run_id = parent.id "
        "WHERE parent.project_id = ? AND parent.candidate_sha256 = ? AND child.origin = 'generated' "
        "AND child.candidate_sha256 != parent.candidate_sha256",
        (run["project_id"], run["candidate_sha256"])).fetchone()[0]


def propose_repair(run_id: int, reference_run_id: int, expected_sha: str, room) -> dict:
    """One Gemini repair of the module of the first divergent step, stored and queued as a child run."""
    with db.connect() as c:
        run = _load(c, run_id)
        reference = _load(c, reference_run_id, run["project_id"])
    if run["candidate_sha256"] != expected_sha:
        raise api_error(409, "stale_candidate", "that run holds another candidate; reload it")
    found, original, modern = _compare(run, reference)
    candidate = _candidate(run)
    scenario = Scenario.model_validate_json(json.dumps(run["scenario"]))
    inputs = execution.initial_datasets(candidate, scenario)
    try:
        evidence_for(candidate, found, original, modern, inputs)  # refuse before any model is set up
    except IntelligenceError as error:
        raise api_error(409, "not_repairable", str(error))
    with _lock:
        if run_id in _repairing:
            raise api_error(409, "repair_in_progress", "a repair is already being generated for this run")
        _repairing.add(run_id)
    try:
        budget = Budget(**budget_settings())
        with db.connect() as c:
            used = _attempts(c, run)
            room(c)
        if used >= budget.max_repairs:
            raise api_error(409, "attempts_exhausted", "all repair attempts for this candidate are used",
                            attempts=used)
        made, calls = _ask(candidate, found, original, modern, inputs, budget)
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            child = runner.create(c, project_id=run["project_id"], snapshot_id=run["snapshot_id"],
                                  side="python", candidate=made.candidate, scenario=scenario,
                                  origin="generated", parent_run_id=run_id)
            c.execute("UPDATE workflow_runs SET ai_calls = ? WHERE id = ?", (json.dumps(calls), child))
        runner.submit(child)
    finally:
        with _lock:
            _repairing.discard(run_id)
    return {"id": child, "parent_run_id": run_id, "reference_run_id": reference_run_id, "status": "queued",
            "step_id": made.step_id, "program": made.program, "reason": made.reason,
            "previous_candidate_sha256": candidate.candidate_sha256,
            "candidate_sha256": made.candidate.candidate_sha256, "evidence": made.evidence, "ai_calls": calls}


def _ask(candidate, found, original, modern, inputs, budget):
    try:
        gateway = modernize.gateway_factory()
    except (IntelligenceError, ConfigurationError) as error:
        raise api_error(503, "gemini_unavailable", "Gemini is not configured on this backend",
                        error=getattr(error, "code", "configuration"))
    try:
        with usage.collect() as calls:
            made = repair(candidate, found, original, modern, inputs, gemini=gateway, budget=budget)
        return made, calls
    except BudgetExceeded:
        raise api_error(422, "budget_exceeded", "the repair budget is exhausted")
    except IntelligenceError as error:
        if error.code in ("repair_unchanged", "candidate_datasets"):
            raise api_error(502, "invalid_proposal", str(error), error=error.code)
        if error.code == "input_budget":
            raise api_error(422, "budget_exceeded", "the evidence is too large for a repair", error=error.code)
        raise api_error(502, "gemini_failed", "no repair was produced", error=error.code)
    except Exception as error:  # noqa: BLE001 - type only: messages can contain source or secrets
        log.warning("workflow repair failed: %s", type(error).__name__)
        raise api_error(502, "repair_failed", "no repair was produced")
    finally:
        getattr(gateway, "close", lambda: None)()


def judgement(run_id: int) -> dict:
    """The candidate of this run against the one it replaced, on every scenario run for any earlier
    candidate of its lineage. The newest run of each kind counts, so a caller cannot pick results."""
    with db.connect() as c:
        run = _load(c, run_id)
        candidate = _python(run)
        earlier, cursor = [], run
        while cursor["parent_run_id"]:
            cursor = _load(c, cursor["parent_run_id"], run["project_id"])
            digest = cursor["candidate_sha256"]
            if (cursor["side"] == "python" and digest != run["candidate_sha256"]
                    and (cursor["snapshot_id"], cursor["plan_sha256"]) == (run["snapshot_id"], run["plan_sha256"])
                    and digest not in [r["candidate_sha256"] for r in earlier]
                    and _candidate(cursor).modules):
                earlier.append(cursor)
        if not earlier:
            raise api_error(409, "no_parent_candidate", "this run's candidate did not replace another one")
        ids = [r[0] for r in c.execute(
            "SELECT id FROM workflow_runs WHERE project_id = ? AND snapshot_id = ? AND plan_sha256 = ? "
            "ORDER BY id DESC", (run["project_id"], run["snapshot_id"], run["plan_sha256"]))]
        rows = [runner.load(c, i) for i in ids]

    parent = earlier[0]
    lineage = {r["candidate_sha256"] for r in earlier}
    newest: dict[tuple[str, str | None], dict] = {}  # (scenario, python candidate, or None for COBOL)
    for row in rows:
        if row["side"] == "python" and row["candidate"]["modules"]:
            newest.setdefault((row["scenario_sha256"], row["candidate_sha256"]), row)
        elif row["side"] == "cobol" and _finished(row):
            newest.setdefault((row["scenario_sha256"], None), row)
    scenarios = sorted({s for s, digest in newest if digest in lineage | {run["candidate_sha256"]}})

    before, after, view, missing, modes = [], [], [], [], set()
    labels = {}
    for digest in scenarios:
        reference = newest.get((digest, None))
        old, new = (newest.get((digest, r["candidate_sha256"])) for r in (parent, run))
        name = next(r for r in (new, old, reference, *(newest.get((digest, x)) for x in lineage)) if r
                    )["scenario"]["id"]
        labels[digest] = f"{name} ({digest[:8]})"
        entry = {"scenario_id": name, "scenario_sha256": digest, "before": None, "after": None}
        view.append(entry)
        retained = any((digest, x) in newest for x in lineage)  # else only the new candidate has run it
        for key, row, into, needed in (("before", old, before, retained), ("after", new, after, True)):
            absent = [side for side, found in (("cobol", reference), ("python", row))
                      if found is None or not _finished(found)]
            if absent:
                if needed:
                    missing.extend({"scenario_id": name, "scenario_sha256": digest, "candidate": key,
                                    "side": side} for side in absent)
                continue
            found, original, modern = _compare(row, reference)
            modes.add(_mode(original, modern))
            into.append(found.model_copy(update={"scenario_id": digest}))  # ids can repeat across inputs
            entry[key] = {"run_id": row["id"], "reference_run_id": reference["id"], "verdict": found.verdict,
                          "first_divergence": found.first_divergence}

    programs = {m.program: m.python_sha256 for m in _candidate(parent).modules}
    changed = sorted(m.program for m in candidate.modules if programs.get(m.program) != m.python_sha256)
    of_step = {s.step_id: s.program for s in candidate.plan.steps}
    targets = sorted({p.first_divergence for p in before
                      if p.first_divergence and of_step[p.first_divergence] in changed})
    unresolved = [{"scenario_id": labels[p.scenario_id], "step_id": s.step_id, "verdict": s.verdict}
                  for p in after for s in p.steps if s.verdict != "match"]
    unresolved += [{"scenario_id": labels[p.scenario_id], "dataset": name, "verdict": verdict}
                   for p in after for name, verdict in p.final_datasets.items() if verdict != "match"]
    unresolved += [{"scenario_id": labels[p.scenario_id], "order_preserved": p.order_preserved,
                    "verdict": "mismatch" if p.order_preserved is False else "inconclusive"}
                   for p in after if p.order_preserved is not True]

    regressions, still = set(), set()
    decision, all_match = "incomplete", False
    if not missing:
        if not targets:
            raise api_error(409, "no_repair_target",
                            "no changed program was the first difference of the earlier candidate")
        results = [judge(t, before, after) for t in targets]
        for result in results:
            regressions.update(result["regressions"])
            still.update(result["target_still_differs"])
        decision = "rejected" if any(r["decision"] == "rejected" for r in results) else "awaiting_review"
        all_match = results[0]["all_scenarios_match"]
    for digest, label in labels.items():
        regressions = {r.replace(digest, label) for r in regressions}
    mode = modes.pop() if len(modes) == 1 else "mock" if modes else None
    result = {"run_id": run_id, "parent_run_id": parent["id"], "candidate_sha256": run["candidate_sha256"],
            "parent_candidate_sha256": parent["candidate_sha256"],
            "suite_sha256": canonical_sha256(scenarios), "changed_programs": changed, "target_steps": targets,
            "decision": decision, "regressions": sorted(regressions),
            "target_still_differs": sorted(labels[s] for s in still), "all_scenarios_match": all_match,
            "unresolved": unresolved, "scenarios": view, "missing": missing, "execution_mode": mode,
            "review_eligible": decision == "awaiting_review" and all_match and mode == "docker",
            "approval_supported": True, "human_decision": None}
    from . import review  # review imports this module
    result["human_decision"] = review.state(run_id)["human_decision"]
    return result
