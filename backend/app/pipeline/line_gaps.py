"""Gap-driven test inputs for ACCEPT/DISPLAY programs.

Inputs come from the thresholds the COBOL compares its inputs with (or from Gemini when none
distinguishes). Expected outputs are never proposed: a generated case is accepted only when the
original COBOL and the candidate agree on it and the targeted mutant differs."""
from dataclasses import asdict
import hashlib

from app.reports import ComparisonPolicy, GeneratedTest
from app.schemas import ExecuteRequest, TestCase
from .cobol_syntax import parse
from .contracts import (Budget, BudgetExceeded, Executor, GapResult, GeminiGateway, MutationArtifacts,
                        RuleContract, TestWitness)
from .gap_inputs import RecordInput, model, proposals, record_variants
from .gap_inputs import read as read_inputs
from .intelligence import IntelligenceError, TestProposals, _prompt
from .turns import keep_for_reverification, room_for_own_check, take_turns
from .verification import compare, execute_checked, verify

MAX_INPUTS = 60


def _parsed(cobol_source: str, build):
    try:
        return build(parse(cobol_source))
    except (RecursionError, KeyError, IndexError, StopIteration, AttributeError, TypeError) as error:
        raise ValueError(f"the source could not be analyzed ({type(error).__name__})") from None


def candidate_inputs(cobol_source: str, existing: list[str]) -> list[tuple[str, str]]:
    """(stdin, why) pairs, deduplicated by value and bounded."""
    return _parsed(cobol_source, lambda program: proposals(program, existing, MAX_INPUTS))


def strengthen_lines(cobol_source: str, candidate: str, mutations: MutationArtifacts, cases: list[TestCase],
                     rules: list[RuleContract], *, gemini: GeminiGateway, execute: Executor,
                     policy: ComparisonPolicy, budget: Budget) -> GapResult:
    mutations = MutationArtifacts.model_validate(mutations.model_dump(mode="json"))
    mutations.validate_candidate(candidate)
    strengthened = [TestCase.model_validate(case.model_dump()) for case in cases]
    remaining = list(mutations.unresolved)
    generated, witnesses, runs = {}, {}, {}
    existing = [c.stdin for c in strengthened]
    try:
        specs, _ = _parsed(cobol_source, model)
        deterministic = candidate_inputs(cobol_source, existing)
    except RecordInput as error:
        # Records have no fixed form: vary the existing ones and accept Gemini's inputs. Both programs
        # still have to run and agree before a case is accepted.
        specs = None
        try:
            deterministic = _parsed(cobol_source, lambda program: record_variants(program, existing, MAX_INPUTS))
        except ValueError:
            deterministic = []
        if not deterministic:
            remaining.append(f"No automated test inputs: {error}.")
    except ValueError as error:
        remaining.append(f"No automated test inputs: {error}.")
        return GapResult(cases=tuple(strengthened), generated_tests=(), remaining_gaps=tuple(dict.fromkeys(remaining)))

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
        keep_for_reverification(budget, mutations.report.mutants, len(cases), len(strengthened) - len(cases))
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
            "Suggest complete stdin texts, in the form of the examples and the program's ACCEPT statements, that could make the "
            "mutant print something different from the candidate. Suggestions are not evidence.",
            {"inputs": [asdict(s) for s in specs or ()], "examples": existing[:3], "mutant": mutant.description,
             "candidate": candidate, "mutant_source": mutations.sources[mutant.id], "cobol_source": cobol_source}),
            TestProposals, budget=budget, max_tokens=12000)
        return [(text if text.endswith("\n") else text + "\n", "Gemini-suggested input") for text in answer.records
                if (read_inputs(specs, text) is not None and text.count("\n") <= len(specs) if specs is not None
                    else 0 < len(text) <= 2000 and all(c == "\n" or " " <= c <= "~" for c in text))]

    def work(mutant):
        try:
            for source in (lambda: deterministic, lambda: suggestions(mutant)):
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
    added = len(strengthened) - len(cases)
    try:
        checked = None  # with nothing added, the suite is the one the baseline already verified
        if added and room_for_own_check(budget, mutations.report.mutants, len(strengthened), added):
            checked = verify(cobol_source, candidate, strengthened, execute=execute, policy=policy, budget=budget)
        elif added:
            remaining.append("Strengthened-suite check left to the pipeline's re-verification (execution budget)")
        if checked is None:
            pass
        elif checked.mismatched:
            remaining.append(f"candidate_defect: strengthened-suite reverification found {checked.mismatched} mismatch(es)")
        if checked and checked.errored:
            remaining.append(f"Strengthened-suite reverification has {checked.errored} execution error(s)")
    except (BudgetExceeded, ValueError) as error:
        remaining.append(f"Strengthened-suite reverification incomplete ({type(error).__name__})")
    return GapResult(cases=tuple(strengthened), generated_tests=tuple(generated.values()),
                     witnesses=tuple(witnesses.values()), remaining_gaps=tuple(dict.fromkeys(remaining)))
