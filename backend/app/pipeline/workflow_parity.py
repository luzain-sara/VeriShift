"""Compare one scenario's original and modernized workflow executions, from the recorded results only.

A step that did not finish, or whose output was cut short, is inconclusive and never a match."""
from __future__ import annotations

from .workflow_contracts import (ScenarioParity, StepParity, StepResult, Verdict, WorkflowCandidate,
                                 WorkflowExecution, WorkflowPlan)

_WRITES, _READS = {"out", "mod", "inout"}, {"in", "mod", "inout", "stdin"}
_UNFINISHED = {"timeout", "infra_error", "not_executed"}
_REPLACEMENT = "\ufffd"


def _text(cobol: str, python: str, hashes: tuple[dict | None, dict | None], channel: str) -> Verdict:
    """Decoded text can hide a byte difference, so the recorded raw hashes decide where there are any."""
    if cobol != python:
        return "mismatch"
    left, right = ((h or {}).get(channel) for h in hashes)
    if left != right:
        return "mismatch"
    lost = _REPLACEMENT in cobol and None in hashes
    return "inconclusive" if lost else "match"


def _step(planned, cobol: StepResult, python: StepResult, absent: bool = False) -> StepParity:
    def verdict(value: Verdict, differing: tuple = ()) -> StepParity:
        return StepParity(step_id=planned.step_id, verdict=value, differing=differing)

    # the original must have finished, or there is nothing to compare with. When an input was withheld on
    # purpose, the original's own crash IS its behaviour and can be compared, if both record a return code.
    crash = absent and "abended" in (cobol.status, python.status)
    if (cobol.status in _UNFINISHED | {"compile_error"} or (cobol.status == "abended" and not absent)
            or (absent and python.status == "compile_error")
            or (crash and any(s.status == "abended" and s.return_code is None for s in (cobol, python)))
            or python.status in _UNFINISHED
            or cobol.truncated or python.truncated):
        return verdict("inconclusive")
    if cobol.status != python.status:
        return verdict("mismatch", ("status",))
    if cobol.status == "bypassed":
        return verdict("match")
    hashes = (cobol.undecoded_sha256, python.undecoded_sha256)
    found: list[tuple[str, Verdict]] = []
    if cobol.return_code != python.return_code:
        found.append(("return_code", "mismatch"))
    found.append(("stdout", _text(cobol.stdout, python.stdout, hashes, "stdout")))
    for binding in planned.bindings:
        if binding.mode not in _WRITES:
            continue
        left, right = cobol.outputs.get(binding.dd), python.outputs.get(binding.dd)
        if left is None or right is None:  # neither wrote it: nothing shows what should be there
            # unless both crashed on a withheld input, where not writing it is the observed behaviour
            result = ("mismatch" if left is not right
                      else "match" if absent and cobol.status == "abended" else "inconclusive")
        else:
            result = _text(left, right, hashes, f"file:{binding.dd}")
        found.append((f"dataset:{binding.dataset}", result))
    differing = tuple(name for name, result in found if result == "mismatch")
    if differing:
        return verdict("mismatch", differing)
    return verdict("inconclusive" if any(r == "inconclusive" for _, r in found) else "match")


def _roles(plan: WorkflowPlan, steps: list[StepParity], abended: set) -> tuple[list[StepParity], str | None]:
    """The first differing step, and whether each later one can be explained by an earlier difference.
    "propagated" means it consumed something that differed or was not proven equal; it may still hold a
    defect of its own. Only a dataset, a status or a return code reaches a later step; stdout does not."""
    first, tainted_data, control, jobs_hit, crashed, marked = None, set(), set(), set(), set(), []
    for planned, step in zip(plan.steps, steps):
        reads = {b.dataset for b in planned.bindings if b.mode in _READS}
        condition = planned.run_when.references() if planned.run_when else set()
        before = {e.before for e in plan.dependencies if e.after == planned.job_id}
        downstream = bool(reads & tainted_data or condition & control or before & jobs_hit
                          or planned.job_id in crashed)
        if step.verdict == "mismatch":
            role = "first_divergence" if first is None else "propagated" if downstream else "root_cause_candidate"
            first = first or step.step_id
            step = step.model_copy(update={"role": role})
        flow = {"status", "return_code"} & set(step.differing) or (step.verdict == "inconclusive")
        if flow:
            control.add(step.step_id)
            jobs_hit.add(planned.job_id)
        tainted_data.update(d.removeprefix("dataset:") for d in step.differing if d.startswith("dataset:"))
        if flow:
            tainted_data.update(b.dataset for b in planned.bindings if b.mode in _WRITES)
        if step.step_id in abended:
            crashed.add(planned.job_id)
        marked.append(step)
    return marked, first


def compare_executions(candidate: WorkflowCandidate, cobol: WorkflowExecution,
                       python: WorkflowExecution, *, absent_input: bool = False) -> ScenarioParity:
    plan = candidate.plan
    if (cobol.side, python.side) != ("cobol", "python"):
        raise ValueError("the reference must be the COBOL execution and the other the Python one")
    if cobol.scenario_id != python.scenario_id:
        raise ValueError("executions belong to different scenarios")
    if {cobol.candidate_sha256, python.candidate_sha256} != {candidate.candidate_sha256}:
        raise ValueError("executions belong to a different candidate")
    ids = [s.step_id for s in plan.steps]
    sides = []
    for execution in (cobol, python):
        if sorted(s.step_id for s in execution.steps) != sorted(ids):
            raise ValueError("an execution must report every plan step exactly once")
        sides.append({s.step_id: s for s in execution.steps})
    if len({s.execution_mode for e in (cobol, python) for s in e.steps}) != 1:
        raise ValueError("mixed execution provenance")
    abended = {s.step_id for e in sides for s in e.values() if s.status == "abended"}
    steps, first = _roles(plan, [_step(p, sides[0][p.step_id], sides[1][p.step_id], absent_input)
                                 for p in plan.steps], abended)

    verdicts = {s.step_id: s.verdict for s in steps}
    writers: dict[str, list[str]] = {}
    for planned in plan.steps:
        for binding in planned.bindings:
            if binding.mode in _WRITES:
                writers.setdefault(binding.dataset, []).append(planned.step_id)
    final: dict[str, Verdict] = {}
    for name, by in writers.items():
        left, right = cobol.final_datasets.get(name), python.final_datasets.get(name)
        if any(verdicts[s] == "inconclusive" for s in by):   # partial output proves nothing either way
            final[name] = "inconclusive"
        elif left is None and right is None:
            if any(side[s].status != "bypassed" and not (absent_input and side[s].status == "abended")
                   for side in sides for s in by):
                final[name] = "inconclusive"                 # written, but not reported
        else:
            final[name] = "match" if left == right else "mismatch"

    # each side must have run its steps in the plan's order, not merely in the same order as the other
    ran_all = not any(s.status in _UNFINISHED | {"compile_error"} for e in (cobol, python) for s in e.steps)
    order = None
    if ran_all:
        order = cobol.order == python.order and all(
            list(e.order) == [i for i in ids if side[i].status != "bypassed"]
            for e, side in zip((cobol, python), sides))
    seen = [*verdicts.values(), *final.values()]
    overall = ("mismatch" if "mismatch" in seen or order is False
               else "inconclusive" if "inconclusive" in seen else "match")
    return ScenarioParity(scenario_id=cobol.scenario_id, verdict=overall, order_preserved=order,
                          steps=tuple(steps), final_datasets=final, first_divergence=first)


def summarize(plan: WorkflowPlan, scenarios: list[ScenarioParity]) -> dict:
    """Counts for display. A job matches in a scenario only when all of its steps do."""
    def count(verdicts) -> dict:
        return {v: sum(x == v for x in verdicts) for v in ("match", "mismatch", "inconclusive")}

    jobs = {}
    for job in plan.job_order:
        names = {s.step_id for s in plan.steps if s.job_id == job}
        outcomes = []
        for scenario in scenarios:
            found = {s.verdict for s in scenario.steps if s.step_id in names}
            outcomes.append("mismatch" if "mismatch" in found
                            else "inconclusive" if found != {"match"} else "match")
        jobs[job] = count(outcomes)
    return {"scenarios": count([s.verdict for s in scenarios]), "jobs": jobs,
            "order_preserved": count(["match" if s.order_preserved else
                                      "inconclusive" if s.order_preserved is None else "mismatch"
                                      for s in scenarios])}
