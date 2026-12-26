"""Gap-driven test inputs for ACCEPT/DISPLAY programs.

Inputs come from the thresholds the COBOL compares its inputs with (or from Gemini when none
distinguishes). Expected outputs are never proposed: a generated case is accepted only when the
original COBOL and the candidate agree on it and the targeted mutant differs."""
from decimal import Decimal
import hashlib
from itertools import combinations

from app.reports import ComparisonPolicy, GeneratedTest
from app.schemas import ExecuteRequest, TestCase
from .cobol_syntax import parse
from .contracts import (Budget, BudgetExceeded, Executor, GapResult, GeminiGateway, MutationArtifacts,
                        RuleContract, TestWitness)
from .extraction import _sites, _walk
from .intelligence import IntelligenceError, TestProposals, _prompt
from .line_contracts import InputSpec, read_inputs
from .line_derivation import input_model
from .turns import take_turns
from .verification import compare, execute_checked, verify

MAX_INPUTS = 60
_FLIP = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "=": "=", "<>": "<>"}


def model(cobol_source: str) -> tuple[list[InputSpec], list[tuple[int, Decimal, int]]]:
    """(one spec per ACCEPT in order, [(input line, threshold, COBOL line)]).
    Raises ValueError, with the reason, when the inputs are not understood."""
    try:
        program = parse(cobol_source)
        found, count = input_model(program)
    except (RecursionError, KeyError, IndexError, StopIteration, AttributeError, TypeError) as error:
        raise ValueError(f"the source could not be analyzed ({type(error).__name__})") from None
    specs = {s["line"]: InputSpec(**s) for _, s in found.values()}
    if len(specs) != count:
        raise ValueError("some ACCEPT values are not converted with NUMVAL, so their form is unknown")
    by_name = {name: spec["line"] for name, (_, spec) in found.items()}
    thresholds = []
    for _, statement, _ in _sites(program):
        conditions = [statement.condition, *(c for c, _, _ in statement.whens)]
        for condition in conditions:
            for node in _walk(condition):
                if node.get("op") not in _FLIP:
                    continue
                left, right = node.get("left", {}), node.get("right", {})
                if "var" not in left:
                    left, right = right, left
                if left.get("var") in by_name and "num" in right:
                    thresholds.append((by_name[left["var"]], Decimal(right["num"]), statement.line))
    return [specs[n] for n in sorted(specs)], list(dict.fromkeys(thresholds))


def candidate_inputs(cobol_source: str, existing: list[str]) -> list[tuple[str, str]]:
    """(stdin, why) pairs, deduplicated by numeric value and bounded."""
    specs, thresholds = model(cobol_source)
    parsed = [v for stdin in existing if (v := read_inputs(specs, stdin)) is not None]
    bases = parsed[:2] or [{s.line: Decimal(1) for s in specs}]
    step = {s.line: Decimal(1).scaleb(-s.decimal_digits) for s in specs}
    seen = {tuple(v[s.line] for s in specs) for v in parsed}
    found: list[tuple[str, str]] = []

    def add(values, why):
        key = tuple(values[s.line] for s in specs)
        stdin = "".join(format(values[s.line], "f") + "\n" for s in specs)
        if key not in seen and len(found) < MAX_INPUTS and read_inputs(specs, stdin) is not None:
            seen.add(key)
            found.append((stdin, why))

    def around(line, value):
        return (value, value + step[line], value - step[line])

    for base in bases:
        for line, value, at in thresholds:
            for near in around(line, value):
                add(base | {line: near}, f"boundary of input {line} against {value} (COBOL line {at})")
    for (a, x, at_a), (b, y, at_b) in combinations(thresholds, 2):
        if a != b:
            for near_a in around(a, x)[1:]:
                for near_b in around(b, y)[1:]:
                    add(bases[0] | {a: near_a, b: near_b},
                        f"combined boundaries of inputs {a} and {b} (COBOL lines {at_a}, {at_b})")
    for base in bases:  # arithmetic: zero, smallest unit, a rounding-sensitive amount, a negative
        for spec in specs:
            for value in (Decimal(0), step[spec.line], Decimal("100.10"), Decimal(7), -step[spec.line]):
                add(base | {spec.line: value}, f"arithmetic edge value for input {spec.line}")
    return found


def strengthen_lines(cobol_source: str, candidate: str, mutations: MutationArtifacts, cases: list[TestCase],
                     rules: list[RuleContract], *, gemini: GeminiGateway, execute: Executor,
                     policy: ComparisonPolicy, budget: Budget) -> GapResult:
    mutations = MutationArtifacts.model_validate(mutations.model_dump(mode="json"))
    mutations.validate_candidate(candidate)
    strengthened = [TestCase.model_validate(case.model_dump()) for case in cases]
    remaining = list(mutations.unresolved)
    generated, witnesses, runs = {}, {}, {}
    try:
        specs, _ = model(cobol_source)
        proposals = candidate_inputs(cobol_source, [c.stdin for c in strengthened])
    except ValueError as error:
        remaining.append(f"No automated test inputs: {error}.")
        return GapResult(cases=tuple(strengthened), remaining_gaps=tuple(dict.fromkeys(remaining)))

    def execute_one(language, source, case):
        result = execute_checked(ExecuteRequest(language=language, source=source, test_cases=[case]),
                                 execute=execute, budget=budget).results[0]
        if result.execution_mode != mutations.report.execution_mode:
            raise ValueError("execution provenance differs from mutation analysis")
        return result

    def attempt(mutant, stdin, why) -> bool | None:
        identifier = "G-" + hashlib.sha256(stdin.encode("utf-8")).hexdigest()[:16]
        if any(c.id == identifier for c in strengthened):
            return None  # already in the suite: not tried, and costs no proposal
        budget.reserve(proposals=1)
        case = TestCase(id=identifier, stdin=stdin, origin="generated", rule_ids=mutant.rule_ids,
                        description=f"Target {mutant.id}: {why}"[:200])
        if identifier not in runs:
            reference = execute_one("cobol", cobol_source, case)
            modern = execute_one("python", candidate, case) if reference.status == "ok" else None
            runs[identifier] = (reference, modern)
        reference, modern = runs[identifier]
        usable = reference.status == "ok" and not reference.truncated
        kills, accepted = False, False
        if not usable:
            reason = "COBOL reference execution failed or was truncated"
        else:
            altered = execute_one("python", mutations.sources[mutant.id], case)
            previous = witnesses.get(identifier)
            witnesses[identifier] = TestWitness(case_id=identifier, cobol=reference, candidate=modern,
                                                mutants=(previous.mutants if previous else {}) | {mutant.id: altered})
            if any(r.status != "ok" or r.truncated for r in (modern, altered)):
                reason = "Candidate or mutant execution failed; crashes are not distinguishing evidence"
            else:
                kills = compare(modern, altered, origin="generated", policy=policy).verdict == "mismatch"
                if compare(reference, modern, origin="generated", policy=policy).verdict != "match":
                    reason = "Actual candidate differs from COBOL; candidate defect requires separate review"
                    remaining.append(f"candidate_defect:{identifier}: actual candidate differs from COBOL")
                elif kills:
                    accepted, reason = True, "Successful COBOL/candidate agreement and distinguishing mutant output"
                    strengthened.append(case)
                else:
                    reason = "Successful executions did not distinguish the target mutation"
        if accepted or identifier not in generated:
            generated[identifier] = GeneratedTest(id=identifier, target_mutant_ids=[mutant.id],
                                                  rule_ids=mutant.rule_ids, case=case,
                                                  cobol_status=reference.status, kills_target=kills,
                                                  accepted=accepted, reason=reason)
        return accepted

    def suggestions(mutant):
        if budget.used.get("api_calls", 0) >= budget.max_api_calls:
            return []
        answer = gemini.generate(_prompt(
            "Suggest stdin texts, one line per ACCEPT in order and each a plain number, that could make the "
            "mutant print something different from the candidate. Suggestions are not evidence.",
            {"inputs": [s.model_dump() for s in specs], "mutant": mutant.description,
             "candidate": candidate, "mutant_source": mutations.sources[mutant.id], "cobol_source": cobol_source}),
            TestProposals, budget=budget, max_tokens=12000)
        return [(text if text.endswith("\n") else text + "\n", "Gemini-suggested input") for text in answer.records
                if read_inputs(specs, text) is not None and text.count("\n") <= len(specs)]

    def work(mutant):
        try:
            for source in (lambda: proposals, lambda: suggestions(mutant)):
                for stdin, why in source():
                    accepted = attempt(mutant, stdin, why)
                    if accepted:
                        return
                    if accepted is not None:
                        yield False
        except (ValueError, IntelligenceError) as error:
            remaining.append(f"{mutant.id}: proposal failed ({type(error).__name__})")
            return
        remaining.append(f"{mutant.id}: no execution-validated distinguishing test accepted")

    unfinished = take_turns(mutations.report.mutants, work)
    if unfinished:
        remaining.extend(f"{name}: proposal/execution/time budget exhausted; analysis incomplete"
                         for name in unfinished)
        remaining.append("Budget stopped analysis; surviving mutations named above were not fully examined")
    try:
        checked = verify(cobol_source, candidate, strengthened, execute=execute, policy=policy, budget=budget)
        if checked.mismatched:
            remaining.append(f"candidate_defect: strengthened-suite reverification found {checked.mismatched} mismatch(es)")
        if checked.errored:
            remaining.append(f"Strengthened-suite reverification has {checked.errored} execution error(s)")
    except (BudgetExceeded, ValueError) as error:
        remaining.append(f"Strengthened-suite reverification incomplete ({type(error).__name__})")
    return GapResult(cases=tuple(strengthened), generated_tests=tuple(generated.values()),
                     witnesses=tuple(witnesses.values()), remaining_gaps=tuple(dict.fromkeys(remaining)))
