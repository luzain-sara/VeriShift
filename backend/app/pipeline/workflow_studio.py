"""One JSON document for Studio from recorded workflow evidence. It holds only recorded values."""
from __future__ import annotations

from .workflow_contracts import ScenarioParity, WorkflowCandidate, WorkflowExecution
from .workflow_parity import summarize

Result = tuple[ScenarioParity, WorkflowExecution, WorkflowExecution]   # parity, COBOL, Python


def studio_view(candidate: WorkflowCandidate, results: list[Result], repair: dict | None = None) -> dict:
    plan = candidate.plan
    return {
        "candidate_sha256": candidate.candidate_sha256,
        "graph": {
            "nodes": [{"id": s.step_id, "job": s.job_id, "program": s.program,
                       "conditional": s.run_when is not None} for s in plan.steps],
            "edges": [{"from": e.before, "to": e.after, "kind": e.kind, "inferred": e.inferred}
                      for e in plan.dependencies],
            "datasets": [{"step": s.step_id, "dd": b.dd, "dataset": b.dataset, "mode": b.mode}
                         for s in plan.steps for b in s.bindings if b.dataset],
        },
        "modules": [{"program": m.program, "python": m.python_source, "requested_model": m.requested_model,
                     "reused": m.reused, "rules": [r.model_dump(mode="json") for r in m.rules],
                     "rule_refs": {k: [r.model_dump() for r in v] for k, v in m.rule_refs.items()},
                     "uncertainties": list(m.uncertainties)}
                    for m in candidate.modules],
        "scenarios": [{"parity": parity.model_dump(mode="json"), "cobol": cobol.model_dump(mode="json"),
                       "python": python.model_dump(mode="json")} for parity, cobol, python in results],
        "uncertainties": list(candidate.uncertainties),
        "summary": summarize(plan, [parity for parity, _, _ in results]),
        "repair": repair,
    }
