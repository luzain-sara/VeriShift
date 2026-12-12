"""Bounded, independent AST mutations; all execution is injected sandbox execution."""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import io
import tokenize

from app.reports import ComparisonPolicy, Mutant, MutationReport, VerificationReport
from app.schemas import ExecuteRequest, TestCase
from .contracts import Budget, BudgetExceeded, Executor, MutationArtifacts, RuleContract, source_sha256
from .verification import compare, execute_checked


@dataclass(frozen=True)
class MutationPlan:
    """An unexecuted edit, deliberately separate from public execution outcomes."""
    id: str
    operator: str
    rule_ids: tuple[str, ...]
    line: int
    col: int
    description: str
    source: str


_COMPARISONS = {ast.Gt: (">", ">="), ast.Lt: ("<", "<="), ast.Eq: ("==", "!=")}


def _offset(source: str, line: int, byte_col: int) -> int:
    return sum(len(part.encode("utf-8")) for part in source.splitlines(keepends=True)[:line - 1]) + byte_col


def _span(source: str, node: ast.AST) -> tuple[int, int]:
    return (_offset(source, node.lineno, node.col_offset),
            _offset(source, node.end_lineno, node.end_col_offset))


def _rule_ids(node: ast.AST, rules: list[RuleContract]) -> tuple[str, ...]:
    return tuple(sorted(rule.id for rule in rules
                        if any(node.lineno <= line <= node.end_lineno for line in rule.python_lines)))


def _numeric(node: ast.AST) -> tuple[Decimal, bool] | None:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        value = Decimal(str(node.value))
        if value.is_finite() and value.copy_abs() <= Decimal("1000000000"):
            return value, False
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Decimal"
            and len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str) and len(node.args[0].value) <= 30):
        try:
            value = Decimal(node.args[0].value)
            if value.is_finite() and value.copy_abs() <= Decimal("1000000000"):
                return value, True
        except InvalidOperation:
            pass
    return None


def generate_mutants(candidate: str, rules: list[RuleContract], *, budget: Budget) -> list[MutationPlan]:
    """Build stable single-edit plans from unchanged source; consumes mutant reservations.

    Mapped comparison sites precede unmapped ones. Selected mapped numeric assignments
    follow comparison edits. This is deliberately a bounded operator set, not equivalence proof.
    """
    if len(candidate) > 500_000:
        raise ValueError("candidate exceeds source limit")
    tree = ast.parse(candidate, feature_version=(3, 11))
    encoded = candidate.encode("utf-8")
    tokens = list(tokenize.generate_tokens(io.StringIO(candidate).readline))
    lines = candidate.splitlines(keepends=True)
    edits = []
    comparison_numbers = set()
    for node in ast.walk(tree):
        budget.remaining_seconds()
        if not isinstance(node, ast.Compare):
            continue
        associated = _rule_ids(node, rules)
        operands = [node.left, *node.comparators]
        for index, operation in enumerate(node.ops):
            replacement = _COMPARISONS.get(type(operation))
            if replacement:
                old, new = replacement
                left_end = _span(candidate, operands[index])[1]
                right_start = _span(candidate, operands[index + 1])[0]
                for token in tokens:
                    if token.type != tokenize.OP or token.string != old:
                        continue
                    start = _offset(candidate, token.start[0], len(lines[token.start[0] - 1][:token.start[1]].encode("utf-8")))
                    end = start + len(old)
                    if left_end <= start < end <= right_start:
                        edits.append((not bool(associated), start, end, new, "comparison_boundary",
                                      associated, token.start[0], token.start[1], f"{old} -> {new}"))
                        break
        for operand in operands:
            number = _numeric(operand)
            if number is None:
                continue
            comparison_numbers.add(id(operand))
            value, decimal_call = number
            target = operand.args[0] if decimal_call else operand
            start, end = _span(candidate, target)
            for delta in (1, -1):
                changed = value + delta
                replacement = repr(format(changed, "f")) if decimal_call else format(changed, "f")
                edits.append((not bool(associated), start, end, replacement,
                              "threshold_plus_one" if delta > 0 else "threshold_minus_one",
                              associated, target.lineno, target.col_offset,
                              f"threshold {value} -> {changed}"))
    # Mutate only source-mapped business constants; arbitrary counters/format widths are excluded.
    for node in ast.walk(tree):
        budget.remaining_seconds()
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        associated = _rule_ids(node, rules)
        value_node = node.value
        number = _numeric(value_node) if value_node is not None else None
        if not associated or number is None or id(value_node) in comparison_numbers:
            continue
        value, decimal_call = number
        target = value_node.args[0] if decimal_call else value_node
        start, end = _span(candidate, target)
        changed = value + 1
        replacement = repr(format(changed, "f")) if decimal_call else format(changed, "f")
        edits.append((False, start, end, replacement, "numeric_constant", associated,
                      target.lineno, target.col_offset, f"constant {value} -> {changed}"))
    plans, seen = [], {source_sha256(candidate)}
    for _, start, end, replacement, operator, associated, line, col, description in sorted(edits):
        budget.remaining_seconds()
        mutated = (encoded[:start] + replacement.encode("utf-8") + encoded[end:]).decode("utf-8")
        digest = source_sha256(mutated)
        if digest in seen:
            continue
        # A malformed syntax edit cannot become executable evidence.
        ast.parse(mutated, feature_version=(3, 11))
        try:
            budget.reserve(mutants=1)
        except BudgetExceeded:
            break
        seen.add(digest)
        plans.append(MutationPlan(id="M-" + digest[:16], operator=operator, rule_ids=associated,
                                  line=line, col=col, description=description, source=mutated))
    return plans


def _baseline(candidate: str, cases: list[TestCase], baseline: VerificationReport,
              policy: ComparisonPolicy) -> None:
    # Round-trip public models because their nested lists are intentionally mutable.
    checked = VerificationReport.model_validate(baseline.model_dump(mode="json"))
    ids = [case.id for case in cases]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("mutation requires nonempty unique test IDs")
    if checked.candidate_sha256 != source_sha256(candidate) or checked.policy != policy:
        raise ValueError("baseline candidate hash or comparison policy differs")
    if [case.test_case_id for case in checked.cases] != ids:
        raise ValueError("baseline test IDs/order differ from mutation suite")
    if checked.matched != len(ids) or checked.mismatched or checked.errored:
        raise ValueError("mutation requires a completely successful baseline")
    for case, result in zip(cases, checked.cases):
        if result.origin != (case.origin or "manual"):
            raise ValueError("baseline test origin differs")
        if any(r.status != "ok" or r.truncated or r.execution_mode != checked.execution_mode
               for r in (result.cobol, result.python)):
            raise ValueError("baseline execution is incomplete or provenance differs")
        if compare(result.cobol, result.python, origin=result.origin, policy=policy).verdict != "match":
            raise ValueError("baseline evidence does not match")


def mutate(candidate: str, rules: list[RuleContract], cases: list[TestCase], *,
           baseline: VerificationReport, execute: Executor, policy: ComparisonPolicy,
           budget: Budget) -> MutationArtifacts:
    """Score independent temporary mutants against successful cached candidate outputs.

    The caller must retain the original TestCase inputs: public baseline reports bind
    source hashes and case IDs but do not contain stdin/file hashes.
    """
    _baseline(candidate, cases, baseline, policy)
    unresolved = []
    plans = generate_mutants(candidate, rules, budget=budget)
    if budget.used.get("mutants", 0) >= budget.max_mutants:
        unresolved.append("Mutation budget reached; operator/site enumeration may be incomplete")
    if not plans:
        unresolved.append("No actionable mutation plans within the supported operators and budget")
    return _score_plans(candidate, plans, cases, baseline=baseline, execute=execute,
                        policy=policy, budget=budget, unresolved=unresolved)


def retest_mutations(candidate: str, artifacts: MutationArtifacts, cases: list[TestCase], *,
                     baseline: VerificationReport, execute: Executor, policy: ComparisonPolicy,
                     budget: Budget) -> MutationArtifacts:
    """Rescore the SAME temporary sources on new cases without generating more mutants."""
    artifacts = MutationArtifacts.model_validate(artifacts.model_dump(mode="json"))
    artifacts.validate_candidate(candidate)
    _baseline(candidate, cases, baseline, policy)
    if artifacts.report.execution_mode != baseline.execution_mode:
        raise ValueError("mutation and new baseline provenance differ")
    plans = [MutationPlan(id=m.id, operator=m.operator, rule_ids=tuple(m.rule_ids),
                          line=m.line, col=m.col or 0, description=m.description,
                          source=artifacts.sources[m.id]) for m in artifacts.report.mutants]
    return _score_plans(candidate, plans, cases, baseline=baseline, execute=execute,
                        policy=policy, budget=budget, unresolved=list(artifacts.unresolved))


def _score_plans(candidate, plans, cases, *, baseline, execute, policy, budget, unresolved):
    mutants, sources = [], {}
    for plan in plans:
        if not plan.rule_ids:
            unresolved.append(f"{plan.id}: source-linked business-rule association unavailable")
        try:
            response = execute_checked(ExecuteRequest(language="python", source=plan.source, test_cases=cases),
                                       execute=execute, budget=budget)
        except BudgetExceeded:
            unresolved.append(f"{plan.id}: execution/time budget exhausted; remaining plans unexecuted")
            break
        except ValueError as error:
            unresolved.append(f"{plan.id}: invalid executor evidence ({type(error).__name__}); not scored")
            continue
        results = response.results
        if any(result.execution_mode != baseline.execution_mode for result in results):
            raise ValueError("mutant evidence provenance differs from baseline")
        if any(result.status == "infra_error" or result.truncated for result in results):
            unresolved.append(f"{plan.id}: infrastructure failure or truncated output; not scored")
            continue
        if any(result.status == "compile_error" for result in results):
            status, killed_by = "invalid", []
        elif any(result.status == "timeout" for result in results):
            status, killed_by = "timeout", []
        elif any(result.status == "runtime_error" for result in results):
            status, killed_by = "invalid", []
        else:
            killed_by = [case.id for case, original, changed in zip(cases, baseline.cases, results)
                         if compare(original.python, changed, origin=case.origin or "manual", policy=policy).verdict == "mismatch"]
            status = "killed" if killed_by else "survived"
        mutants.append(Mutant(id=plan.id, operator=plan.operator, rule_ids=list(plan.rule_ids), line=plan.line,
                              col=plan.col, description=plan.description, source_sha256=source_sha256(plan.source),
                              status=status, killed_by=killed_by))
        sources[plan.id] = plan.source
    counts = Counter(mutant.status for mutant in mutants)
    denominator = len(mutants) - counts["invalid"]
    report = MutationReport(execution_mode=baseline.execution_mode, candidate_sha256=source_sha256(candidate),
                            total=len(mutants), killed=counts["killed"], survived=counts["survived"],
                            timeout=counts["timeout"], invalid=counts["invalid"],
                            suspected_equivalent=counts["suspected_equivalent"],
                            score=counts["killed"] / denominator if denominator else None, mutants=mutants)
    artifacts = MutationArtifacts(report=report, sources=sources, unresolved=tuple(dict.fromkeys(unresolved)))
    artifacts.validate_candidate(candidate)
    return artifacts
