"""Human Accept, Reject and Edit of workflow candidates. Eligibility is computed here from stored runs,
never from anything a client says. An acceptance is a local record: it deploys and writes nothing."""
import json

from .. import db
from ..errors import api_error
from ..pipeline.contracts import source_sha256
from ..pipeline.workflow_contracts import Scenario, WorkflowCandidate, canonical_sha256
from ..projects import store
from ..projects.ingest import DECLARED_SCENARIOS as DECLARED
from . import execution, graph, runner
from .lifecycle import _candidate, _compare, _execution, _finished, _load, _mode


# Applications whose requirement is known to the server, so that leaving out a declaration cannot drop it:
# conditional-batch, where the original fails without TXNIN and a translation was seen to report success.
KNOWN_ABSENT = {("TXNVAL", "TXNIN")}  # (program, DD)


def _required(conn, run: dict, candidate: WorkflowCandidate) -> tuple[dict[str, dict], list[str]]:
    """{data hash: {"scenario_id", "datasets", "sources"}} that an acceptance must cover, and blockers.
    The snapshot's own data and declared scenarios, plus every input ever run in this project that supplies
    this workflow's datasets. No plan, snapshot or candidate hash narrows that: a client can change them."""
    found: dict[str, dict] = {}
    blockers: list[str] = []
    external = {d.name for d in candidate.plan.datasets if d.external}

    def need(name: str, datasets: dict, source: str, absent: tuple = ()) -> None:
        data = execution.initial_datasets(candidate, Scenario(id="x", datasets=datasets, absent=absent))
        entry = found.setdefault(canonical_sha256(data), {"scenario_id": name, "datasets": datasets,
                                                          "absent": sorted(absent), "sources": []})
        if source not in entry["sources"]:
            entry["sources"].append(source)

    files = store.file_contents(conn, run["snapshot_id"])
    defaults = graph.intake(files).defaults
    if external <= set(defaults):
        need("preview", {k: v for k, v in defaults.items() if k in external}, "snapshot_data")
    for step in candidate.plan.steps:
        for b in step.bindings:
            if (step.program, b.dd) in KNOWN_ABSENT and b.dataset in external:
                if external - {b.dataset} <= set(defaults):
                    need(f"absent-{b.dataset}", {k: v for k, v in defaults.items() if k in external - {b.dataset}},
                         "known_requirement", (b.dataset,))
                else:
                    blockers.append("scenarios_unreadable")  # cannot be built, so nothing is accepted
    declared = next((path for path in files if path.casefold() == DECLARED), None)  # as the importer matches
    if declared:
        try:
            listed = json.loads(files[declared])
            if not isinstance(listed, list):
                raise ValueError
            for item in listed:
                absent = item.get("absent", [])
                if not isinstance(absent, list) or any(b.mode == "stdin" and b.dataset in absent
                                                       for t in candidate.plan.steps for b in t.bindings):
                    raise ValueError
                data = {k: v for k, v in {**defaults, **item["datasets"]}.items() if k not in absent}
                if not (set(absent) <= external - set(item["datasets"])
                        and set(item["datasets"]) <= external <= set(data) | set(absent)):  # no misspelled name
                    raise ValueError
                need(str(item["id"]), {k: v for k, v in data.items() if k in external}, "declared", tuple(absent))
        except (ValueError, KeyError, TypeError):
            blockers.append("scenarios_unreadable")
    for row in conn.execute("SELECT id, scenario FROM workflow_runs WHERE project_id = ? ORDER BY id",
                            (run["project_id"],)):
        scenario = Scenario.model_validate_json(row["scenario"])
        lacking = external - set(scenario.datasets) - set(scenario.absent)
        unread = (set(scenario.datasets) | set(scenario.absent)) - external
        # A dataset added since is filled from the snapshot's data. One that may have been renamed, or cannot
        # be filled, blocks: an earlier input is never dropped quietly.
        if lacking and (unread or not lacking <= set(defaults)):
            blockers.append(f"earlier_input_not_covered:{row['id']}:{scenario.id}")
            continue
        data = {k: v for k, v in {**defaults, **scenario.datasets}.items() if k not in scenario.absent}
        need(scenario.id, {k: v for k, v in data.items() if k in external}, "run",
             tuple(n for n in scenario.absent if n in external))
    return found, blockers


def _assess(conn, run: dict, candidate: WorkflowCandidate) -> dict:
    """Eligibility of this candidate on this snapshot, and a revision naming the evidence it rests on."""
    required, problems = _required(conn, run, candidate)
    blockers = []
    for problem in problems:
        code, _, rest = problem.partition(":")
        earlier, _, name = rest.partition(":")
        blockers.append({"code": code, "run_id": earlier, "scenario_id": name} if rest else {"code": code})
    runs = [runner.load(conn, r[0]) for r in conn.execute(
        "SELECT id FROM workflow_runs WHERE project_id = ? AND snapshot_id = ? AND plan_sha256 = ? ORDER BY id DESC",
        (run["project_id"], run["snapshot_id"], run["plan_sha256"]))]

    def key(row: dict) -> str:
        scenario = Scenario.model_validate_json(json.dumps(row["scenario"]))
        return canonical_sha256(execution.initial_datasets(_candidate(row), scenario))

    keyed = [(key(r), r) for r in runs]
    scenarios, evidence = [], []
    for digest, wanted in required.items():
        entry = {"scenario_id": wanted["scenario_id"], "input_sha256": digest, "sources": wanted["sources"],
                 "datasets": wanted["datasets"], "absent": wanted["absent"], "python_run_id": None, "cobol_run_id": None, "verdict": None}
        scenarios.append(entry)
        python = next((r for k, r in keyed if k == digest and r["side"] == "python"
                       and r["candidate_sha256"] == candidate.candidate_sha256), None)  # newest, whatever its state
        cobol = python and next((r for k, r in keyed if r["side"] == "cobol"
                                 and r["scenario_sha256"] == python["scenario_sha256"]), None)

        def block(code: str) -> None:
            blockers.append({"code": code, "scenario_id": wanted["scenario_id"], "input_sha256": digest})

        if python is None:
            block("not_verified")
            continue
        entry["python_run_id"] = python["id"]
        if cobol is None:
            block("no_original_run")
            continue
        entry["cobol_run_id"] = cobol["id"]
        evidence.append([digest, [[r["id"], r["status"], r["execution"]] for r in (python, cobol)]])
        if wanted["absent"] and _finished(python) and _finished(cobol) and cobol["status"] != "completed":
            # Without the input the original fails. Success in Python is a shown difference; two failures
            # are not shown to be equivalent. Neither is ever accepted.
            entry["verdict"] = "mismatch" if python["status"] == "completed" else "inconclusive"
            block("missing_input_discrepancy" if python["status"] == "completed" else "missing_input_unproven")
            continue
        if not (_finished(python) and _finished(cobol)) or {python["status"], cobol["status"]} != {"completed"}:
            block("execution_not_completed")
            continue
        parity, original, modern = _compare(python, cobol)
        entry["verdict"] = parity.verdict
        if parity.verdict != "match" or parity.order_preserved is not True:
            block("mismatch" if parity.verdict == "mismatch" else "inconclusive")
        if _mode(original, modern) != "docker":
            block("not_real_execution")
    if not required:
        blockers.append({"code": "no_scenarios"})
    return {"candidate_sha256": candidate.candidate_sha256, "eligible": not blockers, "blockers": blockers,
            "required_scenarios": scenarios,
            "evidence_revision": canonical_sha256([candidate.candidate_sha256, run["snapshot_id"], run["plan_sha256"],
                                                   sorted(required), sorted(evidence, key=lambda e: e[0])])}


def _with_candidate(conn, run_id: int) -> tuple[dict, WorkflowCandidate]:
    run = _load(conn, run_id)
    candidate = _candidate(run)
    if not candidate.modules or {m.program for m in candidate.modules} != {p.program for p in candidate.programs}:
        raise api_error(409, "candidate_not_ready", "that run has no complete Python candidate")
    return run, candidate


def history(conn, run: dict) -> list[dict]:
    """Every recorded decision about this candidate on this snapshot, oldest first."""
    return [dict(r) | {"evidence": json.loads(r["evidence"])} for r in conn.execute(
        "SELECT * FROM workflow_reviews WHERE project_id = ? AND snapshot_id = ? AND candidate_sha256 = ? ORDER BY id",
        (run["project_id"], run["snapshot_id"], run["candidate_sha256"]))]


def current_decision(decisions: list[dict], assessed: dict) -> str | None:
    """A rejection stands until a later decision; an acceptance only while its evidence is unchanged."""
    verdicts = [d for d in decisions if d["decision"] != "edit"]
    if not verdicts:
        return None
    last = verdicts[-1]
    if last["decision"] == "approve" and not (assessed["eligible"]
                                              and last["evidence_revision"] == assessed["evidence_revision"]):
        return None
    return last["decision"]


def state(run_id: int) -> dict:
    with db.connect() as c:
        run, candidate = _with_candidate(c, run_id)
        assessed, decisions = _assess(c, run, candidate), history(c, run)
    return assessed | {"run_id": run_id, "project_id": run["project_id"], "snapshot_id": run["snapshot_id"],
                       "human_decision": current_decision(decisions, assessed), "reviews": decisions}


def _record(conn, run: dict, reviewer: str, decision: str, comment: str, revision: str, evidence) -> dict:
    new = conn.execute(
        "INSERT INTO workflow_reviews (project_id, run_id, snapshot_id, candidate_sha256, reviewer, decision, "
        "comment, evidence_revision, evidence, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (run["project_id"], run["id"], run["snapshot_id"], run["candidate_sha256"], reviewer, decision, comment,
         revision, json.dumps(evidence), db.now())).lastrowid
    row = conn.execute("SELECT * FROM workflow_reviews WHERE id = ?", (new,)).fetchone()
    return dict(row) | {"evidence": evidence}


def _check_candidate(run: dict, expected: str) -> None:
    if run["candidate_sha256"] != expected:
        raise api_error(409, "stale_candidate", "that run holds another candidate; reload it")


def decide(run_id: int, reviewer: str, decision: str, comment: str, expected_sha: str,
           expected_revision: str | None) -> dict:
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")  # no run can be added between the check and the insert
        run, candidate = _with_candidate(c, run_id)
        _check_candidate(run, expected_sha)
        assessed = _assess(c, run, candidate)
        if decision == "approve" and expected_revision is None:
            raise api_error(422, "evidence_revision_required", "send the evidence_revision that was reviewed")
        if expected_revision is not None and expected_revision != assessed["evidence_revision"]:
            raise api_error(409, "stale_evidence", "the verification evidence changed since it was read")
        if decision == "approve" and not assessed["eligible"]:
            raise api_error(409, "not_eligible", "this candidate cannot be accepted", blockers=assessed["blockers"])
        evidence = [{k: s[k] for k in ("scenario_id", "input_sha256", "python_run_id", "cobol_run_id", "verdict")}
                    for s in assessed["required_scenarios"]]
        return _record(c, run, reviewer, decision, comment, assessed["evidence_revision"], evidence)


def edit(run_id: int, editor: str, modules: dict[str, str], comment: str, expected_sha: str, room) -> dict:
    """A new candidate version as a child run, unverified. The earlier one and its history are kept."""
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run, candidate = _with_candidate(c, run_id)
        _check_candidate(run, expected_sha)
        unknown = sorted(set(modules) - {m.program for m in candidate.modules})
        if unknown:
            raise api_error(422, "invalid_candidate", "no such module: " + ", ".join(unknown)[:200])
        changed = tuple(sorted(m.program for m in candidate.modules
                               if m.program in modules and modules[m.program] != m.python_source))
        if not changed:
            raise api_error(409, "no_change", "the edit does not change any module")
        built = tuple(m.model_copy(update={
            "python_source": modules[m.program], "python_sha256": source_sha256(modules[m.program]),
            "explanation": "edited by a person", "reused": False,
            "rules": tuple(r.model_copy(update={"python_lines": ()}) for r in m.rules)})
            if m.program in changed else m for m in candidate.modules)
        updated = candidate.model_copy(update={
            "modules": built, "candidate_sha256": WorkflowCandidate.revision(candidate.plan, built)})
        room(c)
        child = runner.create(c, project_id=run["project_id"], snapshot_id=run["snapshot_id"], side="python",
                              candidate=updated, scenario=Scenario.model_validate_json(json.dumps(run["scenario"])),
                              origin="submitted", parent_run_id=run_id)
        _record(c, run, editor, "edit", comment, "", [{"new_run_id": child, "changed_programs": list(changed),
                                                       "new_candidate_sha256": updated.candidate_sha256}])
    runner.submit(child)
    return {"id": child, "parent_run_id": run_id, "status": "queued", "changed_programs": list(changed),
            "previous_candidate_sha256": candidate.candidate_sha256, "candidate_sha256": updated.candidate_sha256}
