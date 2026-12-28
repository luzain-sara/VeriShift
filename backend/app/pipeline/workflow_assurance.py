"""Mutation testing and targeted tests for a workflow candidate, one program at a time.

Scoring is the existing engine (verify, mutate, retest_mutations) on the datasets each step really
received in the original workflow. A difference at a step's boundary is a difference of the workflow,
so a mutant is run on its own step only. Two findings are never mixed:
  defect          the candidate differs from COBOL: repair it, and no mutant of it is scored
  surviving mutant  the tests do not notice a deliberate change: a test weakness, never repaired"""
from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from app.reports import ComparisonPolicy
from app.schemas import TestCase

from .cobol_syntax import parse
from .contracts import Budget, BudgetExceeded, Executor
from .extraction import _sites, _walk
from .mutation import accounting, completeness, mutate, retest_mutations
from .verification import verify
from .workflow_contracts import Scenario, WorkflowCandidate, WorkflowExecution

MAX_PROPOSALS = 12
_WRITES, _READS = ("out", "mod", "inout"), ("in", "inout", "mod")


def _fields(program) -> dict[str, list]:
    """{record: [(name, offset, width, item)]} for flat records of unsigned display fields."""
    records: dict[str, list] = {}
    broken = set()
    for item in program.items.values():
        if not item.parent:
            continue
        width = item.digits + item.decimals
        if (item.category not in ("numeric", "alphanumeric") or item.signed or item.occurs
                or item.redefines or not width):
            broken.add(item.parent)
            continue
        found = records.setdefault(item.parent, [])
        offset = found[-1][1] + found[-1][2] if found else 0
        found.append((item.name, offset, width, item))
    return {name: fields for name, fields in records.items() if name not in broken}


def boundary_scenarios(candidate: WorkflowCandidate, base: Scenario, *, limit: int = MAX_PROPOSALS) -> list[Scenario]:
    """One-record inputs at the constants any program of the workflow compares a record field with.

    A field is matched to an external dataset by record length only, so these are guesses: a test is
    kept only when the original and the candidate both run it and agree. Deterministic, no model."""
    external = {d.name for d in candidate.plan.datasets if d.external}
    changes: list[tuple[int, int, int, str, str]] = []  # record width, offset, width, text, why
    for source in candidate.programs:
        program = parse(source.cobol_source)
        records = _fields(program)
        by_name = {name: (record, offset, width, item) for record, fields in records.items()
                   for name, offset, width, item in fields}
        for _, statement, _ in _sites(program):
            for condition in (statement.condition, *(c for c, _, _ in statement.whens)):
                for node in _walk(condition):
                    name = node.get("left", {}).get("var")
                    if name not in by_name:
                        continue
                    record, offset, width, item = by_name[name]
                    total = sum(f[2] for f in records[record])
                    right = node.get("right", {})
                    if "num" in right and item.category == "numeric":
                        step = Decimal(1).scaleb(-item.decimals)
                        constant = Decimal(right["num"])
                        for value in (constant, constant + step, constant - step, step, Decimal(1)):
                            digits = str(int(value.scaleb(item.decimals))).zfill(width)
                            if value >= 0 and len(digits) == width:
                                changes.append((total, offset, width, digits,
                                                f"{source.program} line {statement.line}: {name} = {value}"))
                    elif "lit" in right and item.category == "alphanumeric":
                        literal = right["lit"][:width].ljust(width)
                        for text in (literal, ("Z" if literal[0] != "Z" else "Q").ljust(width)):
                            changes.append((total, offset, width, text,
                                            f"{source.program} line {statement.line}: {name} = '{text}'"))
    found: dict[str, Scenario] = {}
    for dataset in sorted(external):
        lines = base.datasets.get(dataset, "").splitlines()
        for total, offset, width, text, why in changes:
            line = next((x for x in lines if len(x) == total), None)
            if line is None or len(found) >= limit:
                continue
            made = line[:offset] + text + line[offset + width:] + "\n"
            if made != base.datasets[dataset] and made not in found:
                found[made] = Scenario(id=f"boundary-{len(found) + 1}", origin="generated", description=why,
                                       datasets=base.datasets | {dataset: made})
    return list(found.values())


def step_cases(candidate: WorkflowCandidate, program: str,
               runs: list[tuple[Scenario, WorkflowExecution]]) -> tuple[list[TestCase], list[str]]:
    """The inputs the program's steps had in the original runs, and why any run gives no case."""
    plan = candidate.plan
    cases, skipped, seen = [], [], set()
    for scenario, execution in runs:
        if execution.side != "cobol":
            raise ValueError("step inputs come from the original COBOL execution")
        results = {s.step_id: s for s in execution.steps}
        data = {d.name: d.content for d in plan.datasets if d.content is not None} | scenario.datasets
        for step in plan.steps:
            result = results[step.step_id]
            if step.program == program:
                name = f"{scenario.id}@{step.step_id}"
                needed = [b for b in step.bindings if b.mode in _READS or b.mode == "stdin"]
                absent = [b.dataset for b in needed if b.dataset not in data and b.mode != "mod"]
                if result.status != "completed" or result.return_code != 0 or result.truncated or absent:
                    # the verifier counts a non-zero return code as a failed run, so it cannot be a baseline
                    skipped.append(f"{name}: {result.status} rc={result.return_code}; not usable as a test")
                else:
                    case = TestCase(
                        id=name, origin="generated" if scenario.origin == "generated" else "initial",
                        stdin=next((data[b.dataset] for b in needed if b.mode == "stdin"), ""),
                        files={b.dd: data.get(b.dataset, "") for b in step.bindings if b.mode in _READS},
                        output_files=[b.dd for b in step.bindings if b.mode in _WRITES])
                    key = (case.stdin, tuple(sorted(case.files.items())))
                    if key not in seen:
                        seen.add(key)
                        cases.append(case)
            data.update({b.dataset: result.outputs[b.dd] for b in step.bindings
                         if b.mode in _WRITES and b.dd in result.outputs})
    return cases, skipped


def _mutants(artifacts, module, steps: list) -> list[dict]:
    jobs = sorted({s.job_id for s in steps})
    return [{"id": f"{module.program}:{m.id}", "program": module.program, "jobs": jobs,
             "steps": [s.step_id for s in steps], "line": m.line, "description": m.description,
             "operator": m.operator, "status": m.status, "killed_by": m.killed_by, "rule_ids": m.rule_ids,
             "source_refs": [r.model_dump() for i in m.rule_ids for r in module.rule_refs.get(i, ())]}
            for m in artifacts.report.mutants]


def _score(mutants: list[dict]) -> dict:
    def of(chosen):
        count = {k: sum(m["status"] == k for m in chosen)
                 for k in ("killed", "survived", "timeout", "invalid", "suspected_equivalent")}
        scored = len(chosen) - count["invalid"]
        return count | {"total": len(chosen), "score": count["killed"] / scored if scored else None}

    # a mutant with no business rule may sit in plumbing (a main guard), so rule-linked ones are also counted
    return of(mutants) | {"rule_linked": of([m for m in mutants if m["rule_ids"]])}


def _key(case: TestCase) -> tuple:
    return case.stdin, tuple(sorted(case.files.items()))


def is_defect(comparison) -> bool:
    """A wrong output, or a candidate that crashed or did not load where the original completed. A timeout,
    lost bytes or a failure of the original or the sandbox proves nothing either way."""
    return comparison.verdict == "mismatch" or (
        comparison.verdict == "python_error" and comparison.python.status.value in ("runtime_error", "compile_error"))


def assure(candidate: WorkflowCandidate, runs: list[tuple[Scenario, WorkflowExecution]], *, execute: Executor,
           run_original: Callable[[Scenario], WorkflowExecution] | None = None,
           proposals: list[Scenario] = (), budget_factory: Callable[[], Budget] = Budget,
           extended: bool = False) -> dict:
    """`run_original` is the workflow runner for the COBOL side; without it no boundary input is tried."""
    policy = ComparisonPolicy()
    original_runs: dict[str, WorkflowExecution] = {}
    programs, defects, unproven, targeted, boundaries = [], [], [], [], []
    initial_mutants, final_mutants = [], []
    for source in candidate.programs:
        module = next(m for m in candidate.modules if m.program == source.program)
        steps = [s for s in candidate.plan.steps if s.program == source.program]
        cases, skipped = step_cases(candidate, source.program, runs)
        entry = {"program": source.program, "steps": [s.step_id for s in steps], "tests": len(cases),
                 "skipped": skipped, "notes": []}
        programs.append(entry)
        if not cases:
            entry["status"] = "not_tested"
            continue
        budget = budget_factory()
        check = dict(execute=execute, policy=policy, budget=budget)
        initial, latest = [], []

        def judged(report, inputs) -> list[str]:
            """Records what did not agree; returns one outcome per input."""
            outcomes = []
            for case, found in zip(inputs, report.cases):
                outcome = "agreed" if found.verdict == "match" else "differed" if is_defect(found) else "inconclusive"
                if outcome != "agreed":
                    (defects if outcome == "differed" else unproven).append(
                        {"program": source.program, "case": case.id, "verdict": found.verdict, "files": case.files,
                         "diffs": [d.model_dump() for d in found.diffs], "python_stderr": found.python.stderr[-600:]})
                outcomes.append(outcome)
            return outcomes

        try:
            baseline = verify(source.cobol_source, module.python_source, cases, **check)
            judged(baseline, cases)
            if baseline.matched != len(cases):
                entry["status"] = "baseline_failed"
                continue
            artifacts = mutate(module.python_source, list(module.rules), cases, baseline=baseline,
                               extended=extended, **check)
            initial = latest = _mutants(artifacts, module, steps)
            survivors = {m.id for m in artifacts.report.mutants if m.status == "survived"}
            added: list[TestCase] = []
            differed = False
            known = {_key(c) for c in cases}
            tried_cases, tried_rows = [], []
            for scenario in proposals if run_original else ():
                row = {"scenario": scenario.id, "why": scenario.description, "program": source.program}
                boundaries.append(row)
                if scenario.id not in original_runs:
                    original_runs[scenario.id] = run_original(scenario)
                found, why_not = step_cases(candidate, source.program, [(scenario, original_runs[scenario.id])])
                new = [c for c in found if _key(c) not in known]
                if not new:
                    row["outcome"] = "duplicate" if found else "not_run"
                    row["detail"] = "; ".join(why_not)
                    continue
                known.add(_key(new[0]))
                tried_cases.append(new[0])
                tried_rows.append(row)
            if tried_cases:
                outcomes = judged(verify(source.cobol_source, module.python_source, tried_cases, **check), tried_cases)
                for row, case, outcome in zip(tried_rows, tried_cases, outcomes):
                    row["outcome"] = outcome
                    differed = differed or outcome == "differed"
                    if outcome == "agreed":
                        added.append(case)
            if added and survivors:
                together = cases + added
                again = verify(source.cobol_source, module.python_source, together, **check)
                artifacts = retest_mutations(module.python_source, artifacts, together, baseline=again,
                                             previous_cases=cases, previous_baseline=baseline, **check)
                latest = _mutants(artifacts, module, steps)
                why = {f"{s.id}@{p.step_id}": s.description for s in proposals for p in steps}
                for case in added:
                    kills = [m.id for m in artifacts.report.mutants if m.id in survivors and case.id in m.killed_by]
                    if kills:  # a test that catches nothing new is not evidence
                        targeted.append({"program": source.program, "case": case.id, "why": why.get(case.id, ""),
                                         "files": case.files, "kills": [f"{source.program}:{k}" for k in kills]})
            entry["status"] = "defect_found" if differed else "scored"
            entry["completeness"] = completeness(artifacts).model_dump()
            entry["notes"] = [*accounting(artifacts)[:1], *artifacts.unresolved]
        except (BudgetExceeded, ValueError) as error:
            entry["status"] = "incomplete"
            entry["notes"].append(f"Stopped: {type(error).__name__}: {error}")
        finally:
            if initial:  # what was scored stays counted on both sides, however the program ended
                entry["before"], entry["after"] = _score(initial), _score(latest)
                initial_mutants += initial
                final_mutants += latest
    return {
        "candidate_sha256": candidate.candidate_sha256,
        "complete": all(p["status"] == "scored" and p["completeness"]["complete"] for p in programs),
        "extended_operators": extended,
        "score_before": _score(initial_mutants), "score_after": _score(final_mutants),
        "programs": programs, "mutants": final_mutants,
        "behavioural_defects": defects,           # need repair
        "inconclusive_checks": unproven,          # need another run, not a repair
        "surviving_mutants": [m["id"] for m in final_mutants if m["status"] == "survived"],  # weak tests
        "targeted_tests": targeted, "boundary_inputs": boundaries,
    }
