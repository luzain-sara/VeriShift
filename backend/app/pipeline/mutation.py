"""Bounded, independent AST mutations; all execution is injected sandbox execution."""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import io
import tokenize
import operator as numeric_operator

from app.reports import ComparisonPolicy, Mutant, MutationReport, VerificationReport
from app.schemas import ExecuteRequest, TestCase
from .contracts import Budget, BudgetExceeded, Executor, MutationArtifacts, RuleContract, source_sha256
from .verification import compare, execute_checked
from .semantics import field_provenance, mapping_usable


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
# Extended operators (opt-in). Priority 4 keeps every base plan, and its order, first.
_ARITHMETIC = {ast.Add: ("+", "-"), ast.Sub: ("-", "+"), ast.Mult: ("*", "/"), ast.Div: ("/", "*")}
_BOOLEAN = {ast.And: ("and", "or"), ast.Or: ("or", "and")}
_ROUNDING = ("ROUND_DOWN", "ROUND_HALF_EVEN")
_RELATIONS = {ast.Gt: numeric_operator.gt, ast.GtE: numeric_operator.ge,
              ast.Lt: numeric_operator.lt, ast.LtE: numeric_operator.le,
              ast.Eq: numeric_operator.eq, ast.NotEq: numeric_operator.ne}


def _split_parts(tree: ast.AST, fields: dict[str, str]) -> set[str]:
    """Identify explicit protocol splits which feed established field provenance."""
    split_names = set()
    field_sources = set()
    assignments, mutated = Counter(), set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    assignments[target.id] += 1
                elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
                    mutated.add(target.value.id)
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                mutated.add(node.func.value.id)
            if not (isinstance(node.func, ast.Name) and node.func.id == 'len'):
                mutated.update(arg.id for arg in node.args if isinstance(arg, ast.Name))
        if not isinstance(node, ast.Assign):
            continue
        if (isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute)
                and node.value.func.attr == 'split' and len(node.value.args) == 1
                and isinstance(node.value.args[0], ast.Constant) and node.value.args[0].value == '|'):
            split_names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        if any(isinstance(t, ast.Name) and t.id in fields for t in node.targets):
            field_sources.update(part.value.id for part in ast.walk(node.value)
                                 if isinstance(part, ast.Subscript) and isinstance(part.value, ast.Name))
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name) or node.id not in split_names or not isinstance(node.ctx, ast.Load):
            continue
        parent = parents.get(node)
        if (isinstance(parent, ast.Subscript) and parent.value is node and isinstance(parent.ctx, ast.Load)
                or isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name)
                and parent.func.id == 'len' and parent.args == [node] and not parent.keywords):
            continue
        # Aliases, returns or other calls can expose/mutate the list; leave them unresolved.
        mutated.add(node.id)
    shadowed_len = any(
        isinstance(node, ast.Name) and node.id == 'len' and isinstance(node.ctx, (ast.Store, ast.Del))
        or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == 'len'
        or isinstance(node, ast.arg) and node.arg == 'len'
        or isinstance(node, ast.alias) and (node.asname or node.name.split('.')[0]) == 'len'
        or isinstance(node, ast.ExceptHandler) and node.name == 'len'
        for node in ast.walk(tree))
    if shadowed_len:
        return set()
    return {name for name in split_names & field_sources if assignments[name] == 1 and name not in mutated}


def _guard_equivalence(node, parts, *, changed_operator=None, changed_number=None):
    """A scoped static argument, never a runtime-equivalence or malformed-input claim."""
    if (len(node.ops) != 1 or not isinstance(node.left, ast.Call)
            or not isinstance(node.left.func, ast.Name) or node.left.func.id != 'len'
            or len(node.left.args) != 1 or not isinstance(node.left.args[0], ast.Name)
            or node.left.args[0].id not in parts):
        return None
    value = _numeric(node.comparators[0])
    if value is None or value[0] != value[0].to_integral_value():
        return None
    old = _RELATIONS.get(type(node.ops[0]))
    new = _RELATIONS.get(changed_operator or type(node.ops[0]))
    if old is None or new is None:
        return None
    threshold = int(value[0])
    changed = threshold if changed_number is None else int(changed_number)
    if old(4, threshold) != new(4, changed):
        return None
    # Relations can change truth only at the two integer thresholds. Checking their
    # adjacent positive integers proves the expression result over len(parts)>=1.
    points = {1, *(n for v in (threshold, changed) for n in (v - 1, v, v + 1) if n >= 1)}
    if all(old(n, threshold) == new(n, changed) for n in points):
        return 'globally-equivalent under the established str.split nonempty-result invariant'
    return 'supported-domain-equivalent for exactly four fields; malformed-record behavior unresolved'


def _fair_edits(edits):
    """Cover distinct sites and rules before repeating variants of an early expression."""
    rules, sites = Counter(), Counter()
    remaining = list(edits)
    while remaining:
        def order(edit):
            priority, start, end, replacement, operation, associated, line, col, description, site = edit
            return (priority, sites[site], min((rules[r] for r in associated), default=0),
                    start, end, replacement, operation)
        selected = min(remaining, key=order)
        remaining.remove(selected)
        sites[selected[-1]] += 1
        rules.update(selected[5])
        yield selected


def _offset(source: str, line: int, byte_col: int) -> int:
    return sum(len(part.encode("utf-8")) for part in source.splitlines(keepends=True)[:line - 1]) + byte_col


def _span(source: str, node: ast.AST) -> tuple[int, int]:
    return (_offset(source, node.lineno, node.col_offset),
            _offset(source, node.end_lineno, node.end_col_offset))


def _rule_ids(node: ast.AST, rules: list[RuleContract]) -> tuple[str, ...]:
    return tuple(sorted(rule.id for rule in rules
                        if mapping_usable(rule)
                        and any(node.lineno <= line <= node.end_lineno for line in rule.python_lines)))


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


def _record_filters(tree):
    """Tests that only decide whether a record is kept: `if c: continue` and comprehension filters.
    Parsing guards (lengths, blank or END lines, bare truth tests) are left alone."""
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and not node.orelse and len(node.body) == 1 \
                and isinstance(node.body[0], ast.Continue):
            found = [(node.test, "False")]
        elif isinstance(node, ast.comprehension):
            found = [(test, "True") for test in node.ifs]
        else:
            continue
        for test, keep_all in found:
            inner = test.operand if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) else test
            if isinstance(inner, (ast.Name, ast.Attribute)) or any(
                    (isinstance(n, ast.Name) and n.id == "len")
                    or (isinstance(n, ast.Constant) and n.value in ("", "END")) for n in ast.walk(test)):
                continue
            yield test, keep_all


def _extended_edits(candidate, tree, tokens, rules, *, budget):
    """Arithmetic, boolean and record-filter operators on rule-mapped lines, and rounding modes."""
    lines = candidate.splitlines(keepends=True)

    def offset(position):
        return _offset(candidate, position[0], len(lines[position[0] - 1][:position[1]].encode("utf-8")))

    def operator_between(kind, text, left, right):
        low, high = _span(candidate, left)[1], _span(candidate, right)[0]
        for token in tokens:
            if token.type == kind and token.string == text and low <= offset(token.start) < high:
                return token
        return None

    tests = {id(part) for node in ast.walk(tree) if isinstance(node, (ast.If, ast.IfExp))
             for part in ast.walk(node.test)}
    for test, keep_all in _record_filters(tree):
        budget.remaining_seconds()
        associated = _rule_ids(test, rules)
        if not associated:
            continue
        start, end = _span(candidate, test)
        for replacement, label, description in (
                (keep_all, "filter_removal", "record filter removed"),
                (f"not ({ast.get_source_segment(candidate, test)})", "filter_negation", "record filter negated")):
            yield (4, start, end, replacement, label, associated, test.lineno, test.col_offset,
                   description, (start, end))
    for node in ast.walk(tree):
        budget.remaining_seconds()
        if isinstance(node, ast.BinOp) and type(node.op) in _ARITHMETIC:
            old, new, left, right = *_ARITHMETIC[type(node.op)], node.left, node.right
            kind, label = tokenize.OP, "arithmetic_operator"
            if not _rule_ids(node, rules) or any(isinstance(n, ast.Constant) and isinstance(n.value, str)
                                                 or isinstance(n, ast.JoinedStr) for n in ast.walk(node)):
                continue
        elif isinstance(node, ast.BoolOp) and id(node) in tests:
            old, new, left, right = *_BOOLEAN[type(node.op)], node.values[0], node.values[1]
            kind, label = tokenize.NAME, "boolean_operator"
            if not _rule_ids(node, rules):
                continue
        elif isinstance(node, ast.Call):
            for argument in [*node.args, *(k.value for k in node.keywords)]:
                name = argument.id if isinstance(argument, ast.Name) else getattr(argument, "attr", None)
                if name != "ROUND_HALF_UP":
                    continue
                start, end = _span(candidate, argument)
                for mode in _ROUNDING:
                    # decimal's rounding constants are their own names, so a literal needs no import.
                    yield (4, start, end, repr(mode), "rounding_mode", _rule_ids(node, rules), argument.lineno,
                           argument.col_offset, f"ROUND_HALF_UP -> {mode}", (start, end))
            continue
        else:
            continue
        token = operator_between(kind, old, left, right)
        if token is not None:
            start = offset(token.start)
            yield (4, start, start + len(old), new, label, _rule_ids(node, rules), token.start[0], token.start[1],
                   f"{old} -> {new}", _span(candidate, node))


def generate_mutants(candidate: str, rules: list[RuleContract], *, budget: Budget,
                     extended: bool = False) -> list[MutationPlan]:
    """Build stable single-edit plans from unchanged source; consumes mutant reservations.

    Mapped numeric comparisons precede constants and unmapped sites, with fair site/rule
    allocation. Deferred parsing/rejection coverage is reported by mutate, never discarded
    as general program equivalence. This remains a bounded operator set.
    """
    return _generate_mutants(candidate, rules, budget=budget, extended=extended)[0]


def _generate_mutants(candidate, rules, *, budget, extended=False):
    if len(candidate) > 500_000:
        raise ValueError("candidate exceeds source limit")
    tree = ast.parse(candidate, feature_version=(3, 11))
    encoded = candidate.encode("utf-8")
    tokens = list(tokenize.generate_tokens(io.StringIO(candidate).readline))
    lines = candidate.splitlines(keepends=True)
    edits = []
    limitations = []
    fields = field_provenance(candidate)
    parts = _split_parts(tree, fields)
    comparison_numbers = set()
    for node in ast.walk(tree):
        budget.remaining_seconds()
        if not isinstance(node, ast.Compare):
            continue
        associated = _rule_ids(node, rules)
        numeric_comparison = any(isinstance(operand, ast.Name) for operand in [node.left, *node.comparators]) and any(
            _numeric(operand) is not None for operand in [node.left, *node.comparators])
        priority = 0 if associated and numeric_comparison else 1 if associated else 3
        site = _span(candidate, node)
        operands = [node.left, *node.comparators]
        for index, operation in enumerate(node.ops):
            replacement = _COMPARISONS.get(type(operation))
            if replacement:
                old, new = replacement
                equivalence = _guard_equivalence(node, parts, changed_operator={'>=': ast.GtE, '<=': ast.LtE, '!=': ast.NotEq}[new])
                if equivalence:
                    limitations.append(f'Parsing comparison at line {node.lineno}: {old} -> {new} is {equivalence}; excluded from normal-domain mutation targets.')
                    continue
                left_end = _span(candidate, operands[index])[1]
                right_start = _span(candidate, operands[index + 1])[0]
                for token in tokens:
                    if token.type != tokenize.OP or token.string != old:
                        continue
                    start = _offset(candidate, token.start[0], len(lines[token.start[0] - 1][:token.start[1]].encode("utf-8")))
                    end = start + len(old)
                    if left_end <= start < end <= right_start:
                        edits.append((priority, start, end, new, "comparison_boundary",
                                      associated, token.start[0], token.start[1], f"{old} -> {new}", site))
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
                equivalence = _guard_equivalence(node, parts, changed_number=changed)
                if equivalence:
                    limitations.append(f'Parsing threshold at line {node.lineno}: {value} -> {changed} is {equivalence}; excluded from normal-domain mutation targets.')
                    continue
                replacement = repr(format(changed, "f")) if decimal_call else format(changed, "f")
                edits.append((priority, start, end, replacement,
                              "threshold_plus_one" if delta > 0 else "threshold_minus_one",
                              associated, target.lineno, target.col_offset,
                              f"threshold {value} -> {changed}", site))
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
        edits.append((2, start, end, replacement, "numeric_constant", associated,
                      target.lineno, target.col_offset, f"constant {value} -> {changed}", _span(candidate, node)))
    if extended:
        edits.extend(_extended_edits(candidate, tree, tokens, rules, budget=budget))
    plans, seen = [], {source_sha256(candidate)}
    for _, start, end, replacement, operator, associated, line, col, description, site in _fair_edits(edits):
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
    return plans, list(dict.fromkeys(limitations))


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
           budget: Budget, extended: bool = False) -> MutationArtifacts:
    """Score independent temporary mutants against successful cached candidate outputs.

    The caller must retain the original TestCase inputs: public baseline reports bind
    source hashes and case IDs but do not contain stdin/file hashes.
    """
    _baseline(candidate, cases, baseline, policy)
    plans, unresolved = _generate_mutants(candidate, rules, budget=budget, extended=extended)
    selected_rules = {identifier for plan in plans for identifier in plan.rule_ids}
    for rule in rules:
        if rule.id not in selected_rules:
            unresolved.append(f'{rule.id}: no selected supported mutation under this operator/site budget; no rule coverage inferred.')
    if budget.used.get("mutants", 0) >= budget.max_mutants:
        unresolved.append("Mutation budget reached; operator/site enumeration may be incomplete")
    if not plans:
        unresolved.append("No actionable mutation plans within the supported operators and budget")
    return _score_plans(candidate, plans, cases, baseline=baseline, execute=execute,
                        policy=policy, budget=budget, unresolved=unresolved)


def retest_mutations(candidate: str, artifacts: MutationArtifacts, cases: list[TestCase], *,
                     baseline: VerificationReport, execute: Executor, policy: ComparisonPolicy,
                     budget: Budget) -> MutationArtifacts:
    """Rescore the SAME temporary sources on new cases without generating more mutants.

    The suite only grows between scorings, so a mutant already killed by cases that are all still
    present stays killed and is not executed again; only the others spend the execution budget."""
    artifacts = MutationArtifacts.model_validate(artifacts.model_dump(mode="json"))
    artifacts.validate_candidate(candidate)
    _baseline(candidate, cases, baseline, policy)
    if artifacts.report.execution_mode != baseline.execution_mode:
        raise ValueError("mutation and new baseline provenance differ")
    plans = [MutationPlan(id=m.id, operator=m.operator, rule_ids=tuple(m.rule_ids),
                          line=m.line, col=m.col or 0, description=m.description,
                          source=artifacts.sources[m.id]) for m in artifacts.report.mutants]
    present = {case.id for case in cases}
    previous = {m.id: m for m in artifacts.report.mutants}
    carried = {i for i, m in previous.items()
               if m.status == "killed" and m.killed_by and set(m.killed_by) <= present}
    return _score_plans(candidate, plans, cases, baseline=baseline, execute=execute,
                        policy=policy, budget=budget, unresolved=list(artifacts.unresolved),
                        previous=previous, carried=carried)


def _score_plans(candidate, plans, cases, *, baseline, execute, policy, budget, unresolved, previous=None, carried=()):
    mutants, sources = [], {}
    exhausted = False
    for plan in plans:
        if plan.id in carried or exhausted:
            # A mutant already scored is never dropped: that would shrink the denominator.
            if previous and plan.id in previous:
                mutants.append(previous[plan.id])
                sources[plan.id] = plan.source
                if plan.id not in carried:
                    unresolved.append(f"{plan.id}: not rescored, budget exhausted; earlier verdict kept")
            continue
        if not plan.rule_ids:
            unresolved.append(f"{plan.id}: source-linked business-rule association unavailable")
        try:
            response = execute_checked(ExecuteRequest(language="python", source=plan.source, test_cases=cases),
                                       execute=execute, budget=budget)
        except BudgetExceeded:
            unresolved.append(f"{plan.id}: execution/time budget exhausted; remaining plans unexecuted")
            exhausted = True
            if previous and plan.id in previous:
                mutants.append(previous[plan.id])
                sources[plan.id] = plan.source
            continue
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
