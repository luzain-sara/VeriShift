"""Mutation-guided loan test proposals, accepted only after injected execution evidence."""
from __future__ import annotations

import ast
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_CEILING
import hashlib
import operator
import re

from app.reports import ComparisonPolicy, GeneratedTest
from app.schemas import ExecuteRequest, ExecResult, TestCase
from .adapters import LoanRecord, parse_record, parse_transcript, serialize_records
from .turns import keep_for_reverification, room_for_own_check, take_turns
from .contracts import (Budget, BudgetExceeded, Executor, GapResult, GeminiGateway,
                        MutationArtifacts, ProtocolSpec, RuleContract, TestWitness)
from .intelligence import IntelligenceError, propose_tests
from .semantics import field_provenance, mapping_usable
from .verification import compare, execute_checked, verify


_ALIASES = {
    'days': 'days', 'overdue_days': 'days', 'days_overdue': 'days', 'ws_days_overdue': 'days',
    'balance': 'balance', 'outstanding': 'balance', 'outstanding_balance': 'balance', 'ws_outstanding': 'balance',
    'rate': 'rate', 'interest_rate': 'rate', 'annual_rate': 'rate', 'ws_interest_rate': 'rate',
}


def _number(node: ast.AST) -> Decimal | None:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        value = Decimal(str(node.value))
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _number(node.operand)
        if value is None:
            return None
        value = -value if isinstance(node.op, ast.USub) else value
    elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'Decimal'
          and len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Constant)
          and isinstance(node.args[0].value, str) and len(node.args[0].value) <= 30):
        try:
            value = Decimal(node.args[0].value)
        except InvalidOperation:
            return None
    else:
        return None
    return value if value.is_finite() and value.copy_abs() <= Decimal('1000000000') else None


def _boundary(candidate: str, mutant: str, line: int, rules: list[RuleContract]) -> tuple[str, Decimal] | None:
    """Recognize one changed simple comparison; descriptions never determine thresholds."""
    tree = ast.parse(candidate, feature_version=(3, 11))
    original = [n for n in ast.walk(tree) if isinstance(n, ast.Compare)]
    changed = [n for n in ast.walk(ast.parse(mutant, feature_version=(3, 11))) if isinstance(n, ast.Compare)]
    if len(original) != len(changed):
        return None
    differences = [(a, b) for a, b in zip(original, changed) if ast.dump(a) != ast.dump(b)]
    if len(differences) != 1:
        return None
    first, second = differences[0]
    if not first.lineno <= line <= first.end_lineno or len(first.ops) != 1 or len(second.ops) != 1:
        return None
    if not any(mapping_usable(rule) and any(first.lineno <= anchor <= first.end_lineno for anchor in rule.python_lines)
               for rule in rules):
        return None
    fields = field_provenance(candidate)
    protocol_split = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                         and n.func.attr == 'split' and len(n.args) == 1
                         and isinstance(n.args[0], ast.Constant) and n.args[0].value == '|'
                         for n in ast.walk(tree))
    for variable, threshold in ((first.left, first.comparators[0]), (first.comparators[0], first.left)):
        if not isinstance(variable, ast.Name):
            continue
        # Never restore a protocol variable whose provenance was invalidated by a transform.
        # Compatibility aliases remain only for narrow fixtures without protocol extraction.
        field = fields.get(variable.id)
        if field is None and not protocol_split:
            field = _ALIASES.get(variable.id.lower())
        value = _number(threshold)
        if field in {'balance', 'rate', 'days'} and value is not None:
            return field, value
    return None


def _key(record: LoanRecord) -> tuple:
    return record.loan_id, record.balance, record.rate, record.days


def _seeds(cases: list[TestCase], protocol: ProtocolSpec) -> list[LoanRecord]:
    records = []
    seen = set()
    for case in cases:
        if case.files or case.output_files or not case.stdin.endswith('\nEND\n'):
            continue
        for line in case.stdin.splitlines()[:-1]:
            try:
                record = parse_record(line, protocol)
            except ValueError:
                continue
            if _key(record) not in seen:
                records.append(record)
                seen.add(_key(record))
    return records


_OPERATIONS = {ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Lt: operator.lt,
               ast.LtE: operator.le, ast.Eq: operator.eq, ast.NotEq: operator.ne}


def _predicate(node: ast.Compare, value: Decimal) -> bool | None:
    if len(node.ops) != 1 or len(node.comparators) != 1 or type(node.ops[0]) not in _OPERATIONS:
        return None
    left, right = node.left, node.comparators[0]
    if isinstance(left, ast.Name) and (number := _number(right)) is not None:
        return _OPERATIONS[type(node.ops[0])](value, number)
    if isinstance(right, ast.Name) and (number := _number(left)) is not None:
        return _OPERATIONS[type(node.ops[0])](number, value)
    return None


def _deterministic(seeds: list[LoanRecord], field: str, threshold: Decimal, protocol: ProtocolSpec,
                   *, candidate: str = '', mutant: str = '', stop_after_seed=None):
    step = Decimal(1) if field == 'days' else Decimal('0.01')
    lower = (threshold / step).to_integral_value(rounding=ROUND_FLOOR) * step
    upper = (threshold / step).to_integral_value(rounding=ROUND_CEILING) * step
    values = list(dict.fromkeys(v.copy_abs() if v.is_zero() else v
                               for v in (lower, upper, lower - step, upper + step)))
    if candidate and mutant:
        original = [n for n in ast.walk(ast.parse(candidate, feature_version=(3, 11))) if isinstance(n, ast.Compare)]
        changed = [n for n in ast.walk(ast.parse(mutant, feature_version=(3, 11))) if isinstance(n, ast.Compare)]
        differences = [(a, b) for a, b in zip(original, changed) if ast.dump(a) != ast.dump(b)]
        if len(original) == len(changed) and len(differences) == 1:
            first, second = differences[0]
            values.sort(key=lambda v: not (_predicate(first, v) is not None
                                           and _predicate(second, v) is not None
                                           and _predicate(first, v) != _predicate(second, v)))
    emitted = set()
    # Try distinguishing values and their neighbors in one context before varying seed records.
    for seed in seeds:
        for value in values:
            data = seed.model_dump()
            data[field] = int(value) if field == 'days' else value
            try:
                record = LoanRecord.model_validate(data)
                fingerprint = _key(record)
                if fingerprint not in emitted:
                    emitted.add(fingerprint)
                    yield record.wire(protocol)
            except ValueError:
                continue
        if stop_after_seed is not None and stop_after_seed():
            return


def _protocol_text(result: ExecResult, policy: ComparisonPolicy) -> str:
    text = result.stdout
    if not policy.exact:
        if 'crlf_to_lf' in policy.allowed_normalizations:
            text = text.replace('\r\n', '\n')
        if 'strip_trailing_spaces' in policy.allowed_normalizations:
            text = re.sub(r' +(?=\r?$)', '', text, flags=re.MULTILINE)
    return text


def strengthen(cobol_source: str, candidate: str, mutations: MutationArtifacts,
               cases: list[TestCase], rules: list[RuleContract], protocol: ProtocolSpec, *,
               gemini: GeminiGateway, execute: Executor, policy: ComparisonPolicy,
               budget: Budget) -> GapResult:
    """Strengthen successful candidate tests without treating mutant crashes as kills.

    The frozen GapResult has no report slot: final candidate discrepancies and incomplete
    reverification are recorded explicitly in remaining_gaps. Raw witnesses stay internal.
    """
    mutations = MutationArtifacts.model_validate(mutations.model_dump(mode='json'))
    mutations.validate_candidate(candidate)
    strengthened = [TestCase.model_validate(case.model_dump()) for case in cases]
    identifiers = [case.id for case in strengthened]
    if not identifiers or any(not name for name in identifiers) or len(set(identifiers)) != len(identifiers):
        raise ValueError('gap analysis requires nonempty unique initial test IDs')
    rule_map = {rule.id: rule for rule in rules}
    if len(rule_map) != len(rules):
        raise ValueError('duplicate business-rule IDs')
    for rule in rules:
        rule.validate_sources(cobol_source, candidate)
    seeds = _seeds(strengthened, protocol)
    seen = {_key(record) for record in seeds}
    generated, witnesses = {}, {}
    attempted = set()
    remaining = list(mutations.unresolved)
    def work(mutant):
        if any(identifier in rule_map and not mapping_usable(rule_map[identifier]) for identifier in mutant.rule_ids):
            remaining.append(f'{mutant.id}: source-linked rule mapping is explicitly unverified; no guessed generation context')
            return
        associated = [rule_map[identifier] for identifier in mutant.rule_ids if identifier in rule_map]
        if not associated or len(associated) != len(mutant.rule_ids):
            remaining.append(f'{mutant.id}: missing source-linked rule context; no guessed test')
            return
        try:
            budget.remaining_seconds()
            boundary = _boundary(candidate, mutations.sources[mutant.id], mutant.line, associated)
            if boundary is not None and seeds:
                proposals = _deterministic(seeds, *boundary, protocol, candidate=candidate,
                                           mutant=mutations.sources[mutant.id],
                                           stop_after_seed=lambda: distinguished)
            else:
                if budget.used.get('api_calls', 0) >= budget.max_api_calls:
                    remaining.append(f'{mutant.id}: boundary is unsupported or ambiguous; no API allowance')
                    return
                suggestions = propose_tests({'mutant': mutant.model_dump(mode='json'),
                                             'candidate': candidate, 'mutant_source': mutations.sources[mutant.id],
                                             'existing_inputs': [case.stdin for case in cases]},
                                            protocol, associated, gemini=gemini, budget=budget)
                proposals = iter(suggestions.records)
        except BudgetExceeded:
            remaining.append(f'{mutant.id}: generation budget exhausted')
            return
        except (ValueError, IntelligenceError) as error:
            remaining.append(f'{mutant.id}: contextual proposal failed ({type(error).__name__})')
            return
        distinguished = False
        for raw in proposals:
            try:
                keep_for_reverification(budget, mutations.report.mutants, len(cases), len(strengthened) - len(cases))
                budget.reserve(proposals=1)
                record = parse_record(raw, protocol)
                fingerprint = _key(record)
                attempt = (mutant.id, fingerprint)
                if fingerprint in seen or attempt in attempted:
                    continue
                attempted.add(attempt)
                stdin = serialize_records([record], protocol)
                identifier = 'G-' + hashlib.sha256(stdin.encode('utf-8')).hexdigest()[:16]
                if identifier in identifiers:
                    remaining.append(f'{mutant.id}: generated ID collision; proposal skipped')
                    continue
                case = TestCase(id=identifier, stdin=stdin, origin='generated', rule_ids=mutant.rule_ids,
                                description=f'Target {mutant.id}: execution-validated boundary proposal')
                reference = execute_checked(ExecuteRequest(language='cobol', source=cobol_source, test_cases=[case]),
                                            execute=execute, budget=budget).results[0]
                reason, accepted, kills = '', False, False
                if reference.execution_mode != mutations.report.execution_mode:
                    raise ValueError('reference provenance differs from mutation analysis')
                if reference.status != 'ok' or reference.truncated:
                    reason = 'COBOL reference execution failed or was truncated'
                else:
                    modern = execute_checked(ExecuteRequest(language='python', source=candidate, test_cases=[case]),
                                             execute=execute, budget=budget).results[0]
                    altered = execute_checked(ExecuteRequest(language='python', source=mutations.sources[mutant.id], test_cases=[case]),
                                              execute=execute, budget=budget).results[0]
                    if any(result.execution_mode != reference.execution_mode for result in (modern, altered)):
                        raise ValueError('mixed execution provenance')
                    previous = witnesses.get(identifier)
                    if previous and any(compare(old, new, origin='generated', policy=policy).verdict != 'match'
                                        for old, new in ((previous.cobol, reference), (previous.candidate, modern))):
                        raise ValueError('reference/candidate output changed between target checks')
                    witnesses[identifier] = TestWitness(case_id=identifier, cobol=reference, candidate=modern,
                        mutants=(previous.mutants if previous else {}) | {mutant.id: altered})
                    if any(result.status != 'ok' or result.truncated for result in (modern, altered)):
                        reason = 'Candidate or mutant execution failed or was truncated; crashes are not distinguishing evidence'
                    else:
                        for result in (reference, modern, altered):
                            parsed = parse_transcript(_protocol_text(result, policy), 1, protocol)
                            if parsed.records[0].loan_id != record.loan_id:
                                raise ValueError('output loan ID differs from proposed input')
                        candidate_comparison = compare(reference, modern, origin='generated', policy=policy)
                        target_comparison = compare(modern, altered, origin='generated', policy=policy)
                        kills = target_comparison.verdict == 'mismatch'
                        if candidate_comparison.verdict != 'match':
                            reason = 'Actual candidate differs from COBOL; candidate defect requires separate review'
                            remaining.append(f'candidate_defect:{identifier}: actual candidate differs from COBOL')
                        elif kills:
                            accepted, reason = True, 'Successful COBOL/candidate agreement and distinguishing mutant output'
                            seen.add(fingerprint)
                            strengthened.append(case)
                            identifiers.append(identifier)
                            distinguished = True
                        else:
                            reason = 'Successful executions did not distinguish the target mutation'
                generated[identifier] = GeneratedTest(id=identifier, target_mutant_ids=[mutant.id], rule_ids=mutant.rule_ids,
                                               case=case, cobol_status=reference.status, kills_target=kills,
                                               accepted=accepted, reason=reason)
            except ValueError as error:
                remaining.append(f'{mutant.id}: rejected unsupported proposal or invalid evidence ({error})')
            yield distinguished
        if not distinguished:
            remaining.append(f'{mutant.id}: no execution-validated distinguishing test accepted')


    unfinished = take_turns(mutations.report.mutants, work)
    for name in unfinished:
        remaining.append(f'{name}: proposal/execution/time budget exhausted; analysis incomplete')
        remaining.append(f'{name}: no execution-validated distinguishing test accepted')
    added = len(strengthened) - len(cases)
    try:
        checked = None  # with nothing added, the suite is the one the baseline already verified
        if added and room_for_own_check(budget, mutations.report.mutants, len(strengthened), added):
            checked = verify(cobol_source, candidate, strengthened, execute=execute, policy=policy, budget=budget)
        elif added:
            remaining.append("Strengthened-suite check left to the pipeline's re-verification (execution budget)")
        if checked is None:
            pass
        elif checked.execution_mode != mutations.report.execution_mode:
            raise ValueError('final verification provenance differs from mutation analysis')
        if checked and checked.mismatched:
            remaining.append(f'candidate_defect: strengthened-suite reverification found {checked.mismatched} mismatch(es)')
        if checked and checked.errored:
            remaining.append(f'Strengthened-suite reverification has {checked.errored} execution error(s)')
    except (BudgetExceeded, ValueError) as error:
        remaining.append(f'Strengthened-suite reverification incomplete ({type(error).__name__})')
    if unfinished:
        remaining.append('Budget stopped analysis; later surviving mutations may remain unexamined')
    return GapResult(cases=tuple(strengthened), generated_tests=tuple(generated.values()),
                     witnesses=tuple(witnesses.values()), remaining_gaps=tuple(dict.fromkeys(remaining)))
