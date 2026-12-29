"""One focused repair of the first divergent step's module, from recorded workflow evidence.

It only proposes a new candidate. The caller re-runs every scenario on it, `judge` rejects a failed or
regressive one, and a person accepts it. The earlier candidate is left as it was."""
from __future__ import annotations

from typing import NamedTuple

from .contracts import Budget, GeminiGateway, GenericProtocol, source_sha256
from .intelligence import IntelligenceError, suggest_repair
from .workflow import INSTRUCTIONS, _strings
from .workflow_contracts import ScenarioParity, WorkflowCandidate, WorkflowExecution

_LIMIT = 4_000
_READS = {"in", "mod", "inout"}


class Repair(NamedTuple):
    candidate: WorkflowCandidate
    step_id: str
    program: str
    reason: str
    evidence: dict


def _cut(text: str | None) -> str | None:
    return text if text is None or len(text) <= _LIMIT else text[:_LIMIT] + "\n[cut]"


def evidence_for(candidate: WorkflowCandidate, parity: ScenarioParity, cobol: WorkflowExecution,
                 python: WorkflowExecution, inputs: dict[str, str]) -> dict:
    step_id = parity.first_divergence
    if step_id is None:
        raise IntelligenceError("repair_evidence", "No behavioural difference was observed; nothing to repair.")
    for step in parity.steps:
        if step.step_id == step_id:
            break
        if step.verdict == "inconclusive":
            raise IntelligenceError("repair_evidence", f"{step.step_id} is inconclusive and runs earlier; "
                                                       "resolve it before repairing a later step.")
    planned = next(s for s in candidate.plan.steps if s.step_id == step_id)
    found = next(s for s in parity.steps if s.step_id == step_id)
    original = next(s for s in cobol.steps if s.step_id == step_id)
    modern = next(s for s in python.steps if s.step_id == step_id)
    produced = {b.dataset: (s.step_id, b.dd) for s in candidate.plan.steps for b in s.bindings
                if b.mode in ("out", "mod")}

    def read(dataset: str) -> str | None:  # what the original step was given
        if dataset in inputs:
            return inputs[dataset]
        by = produced.get(dataset)
        return next((s.outputs.get(by[1]) for s in cobol.steps if by and s.step_id == by[0]), None)

    evidence = {
        "scenario": parity.scenario_id, "step": step_id, "differs_in": list(found.differing),
        "inputs": {b.dd: _cut(read(b.dataset)) for b in planned.bindings if b.mode in ("in", "inout")},
        "expected": {"return_code": original.return_code, "stdout": _cut(original.stdout),
                     "outputs": {k: _cut(v) for k, v in original.outputs.items()}},
        "actual": {"return_code": modern.return_code, "stdout": _cut(modern.stdout),
                   "stderr": _cut(modern.stderr), "outputs": {k: _cut(v) for k, v in modern.outputs.items()}},
        "jcl": [b.ref.model_dump() for b in planned.bindings],
        "downstream_affected": [s.step_id for s in parity.steps if s.role == "propagated"],
    }
    withheld = sorted(b.dd for b in planned.bindings if b.mode in _READS and b.dataset not in inputs
                      and b.dataset not in produced)
    if withheld:  # only then: the evidence of every other repair stays as it was
        evidence["absent_inputs"] = withheld  # no file at all behind these DD names; not an empty file
        evidence["expected"] |= {"status": original.status, "stderr": _cut(original.stderr)}
        evidence["actual"]["status"] = modern.status
    return evidence


def repair(candidate: WorkflowCandidate, parity: ScenarioParity, cobol: WorkflowExecution,
           python: WorkflowExecution, inputs: dict[str, str], *, gemini: GeminiGateway,
           budget: Budget) -> Repair:
    evidence = evidence_for(candidate, parity, cobol, python, inputs)
    program = next(s.program for s in candidate.plan.steps if s.step_id == evidence["step"])
    module = next(m for m in candidate.modules if m.program == program)
    source = next(p for p in candidate.programs if p.program == program)
    suggestion = suggest_repair(source.cobol_source, module.python_source, evidence, GenericProtocol(),
                                list(module.rules), gemini=gemini, budget=budget,
                                extra_instructions=INSTRUCTIONS)
    if suggestion.candidate == module.python_source:
        raise IntelligenceError("repair_unchanged", "The suggested repair does not change the module.")
    if {s for s in _strings(module.python_source) if s.startswith("DD_")} - _strings(suggestion.candidate):
        raise IntelligenceError("candidate_datasets", "The repair drops a dataset binding.")
    fixed = module.model_copy(update={  # line mappings belonged to the old text
        "python_source": suggestion.candidate, "python_sha256": source_sha256(suggestion.candidate),
        "explanation": suggestion.reason, "reused": False,
        "rules": tuple(r.model_copy(update={"python_lines": ()}) for r in module.rules)})
    modules = tuple(fixed if m.program == program else m for m in candidate.modules)
    updated = candidate.model_copy(update={"modules": modules,
                                           "candidate_sha256": WorkflowCandidate.revision(candidate.plan, modules)})
    return Repair(updated, evidence["step"], program, suggestion.reason, evidence)


def judge(target: str, before: list[ScenarioParity], after: list[ScenarioParity]) -> dict:
    """Every retained scenario must have been run again. A passing verdict still waits for a person."""
    new = {p.scenario_id: p for p in after}
    regressions = []
    for old in before:
        current = new.get(old.scenario_id)
        if current is None:
            regressions.append(f"{old.scenario_id}: not run again")
            continue
        now = {s.step_id: s.verdict for s in current.steps}
        regressions += [f"{old.scenario_id}: {s.step_id} matched before and is now {now.get(s.step_id)}"
                        for s in old.steps if s.verdict == "match" and now.get(s.step_id) != "match"]
    unfixed = [p.scenario_id for p in after for s in p.steps if s.step_id == target and s.verdict != "match"]
    return {"decision": "rejected" if regressions or unfixed or not after else "awaiting_review",
            "regressions": regressions, "target_still_differs": unfixed,
            "all_scenarios_match": bool(after) and all(p.verdict == "match" for p in after)}


def repair_record(previous: WorkflowCandidate, made: Repair, before: list[ScenarioParity],
                  after: list[ScenarioParity], *, seeded_defect: str | None = None) -> dict:
    """What a reviewer and Studio need to compare before and after. Nothing here is an approval."""
    code = {name: next(m.python_source for m in c.modules if m.program == made.program)
            for name, c in (("before", previous), ("after", made.candidate))}
    return {"step": made.step_id, "program": made.program, "reason": made.reason, "seeded_defect": seeded_defect,
            "previous_candidate_sha256": previous.candidate_sha256,
            "repaired_candidate_sha256": made.candidate.candidate_sha256,
            "python_before": code["before"], "python_after": code["after"], "evidence": made.evidence,
            "parity_before": [p.model_dump(mode="json") for p in before],
            "parity_after": [p.model_dump(mode="json") for p in after],
            "judgement": judge(made.step_id, before, after), "accepted_by_a_person": False}
