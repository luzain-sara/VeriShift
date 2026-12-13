"""Conservative, static loan-protocol provenance and rule-anchor refinement.

These helpers inspect ASTs only. They never execute candidate code or establish
behavioral equivalence. Unsupported shapes produce missing provenance/limitations.
"""
from __future__ import annotations

import ast
import re

from .contracts import RuleContract

_FIELDS = ('loan_id', 'balance', 'rate', 'days')
_LINE = 'protocol-line'
_PARTS = 'protocol-parts'
_CONVERSIONS = {'Decimal', 'int', 'str'}


def mapping_usable(rule: RuleContract) -> bool:
    """Manual fixture anchors remain usable; automatically rejected hints are not proof."""
    return bool(rule.python_lines) and not any(
        note.startswith('Automatic AST mapping unavailable') for note in rule.uncertainties)


def _trusted_symbols(tree: ast.AST) -> set[str]:
    """Do not treat a shadowed builtin/import as a trusted protocol primitive."""
    trusted = {'input', 'int', 'str', 'len'}
    shadowed = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            shadowed.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            shadowed.add(node.name)
        elif isinstance(node, ast.arg):
            shadowed.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            shadowed.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                name = alias.asname or alias.name.split('.')[0]
                if (isinstance(node, ast.Import) and alias.name == 'sys' and name == 'sys'
                        or isinstance(node, ast.ImportFrom) and node.level == 0
                        and node.module == 'decimal' and alias.name == name == 'Decimal'):
                    trusted.add(name)
                else:
                    shadowed.add(name)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
            root = node.value
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(root, ast.Name):
                shadowed.add(root.id)
    return trusted - shadowed


def _transparent_functions(tree: ast.AST, conversions: set[str]) -> set[str]:
    """Recognize simple parsing wrappers, allowing an exception fallback of None."""
    result = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or len(node.args.args) != 1 or node.decorator_list:
            continue
        parameter = node.args.args[0].arg
        if any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == parameter
               for n in ast.walk(node)):
            continue

        def preserves(value):
            if isinstance(value, ast.Name):
                return value.id == parameter
            if isinstance(value, ast.Call) and not value.keywords:
                if isinstance(value.func, ast.Name) and value.func.id in conversions and len(value.args) == 1:
                    return preserves(value.args[0])
                if (isinstance(value.func, ast.Attribute) and value.func.attr in {'strip', 'rstrip', 'lstrip'}
                        and not value.args):
                    return preserves(value.func.value)
            return False

        returns = [n.value for n in ast.walk(node) if isinstance(n, ast.Return)]
        useful = [value for value in returns if not (isinstance(value, ast.Constant) and value.value is None)]
        if useful and all(preserves(value) for value in useful):
            # A wrapper with arithmetic/control branches outside try/except is not a converter.
            allowed = (ast.Return, ast.Try, ast.Pass, ast.Expr)
            if all(isinstance(n, allowed) for n in node.body):
                result.add(node.name)
    definitions = [n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    rebound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))}
    rebound.update(n.arg for n in ast.walk(tree) if isinstance(n, ast.arg))
    rebound.update(n.name for n in ast.walk(tree) if isinstance(n, (ast.ClassDef, ast.ExceptHandler)) and n.name)
    rebound.update(alias.asname or alias.name.split('.')[0] for node in ast.walk(tree)
                   if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names)
    return {name for name in result if definitions.count(name) == 1 and name not in rebound}


def field_provenance(candidate: str) -> dict[str, str]:
    """Infer frozen pipe-field roles from stdin split positions and transparent copies.

    Variable spellings do not determine roles. Conflicting assignments lose their
    inference. Calls to arbitrary helpers and arithmetic transforms are not treated
    as identity-preserving field conversions.
    """
    tree = ast.parse(candidate, feature_version=(3, 11))
    trusted = _trusted_symbols(tree)
    conversions = _CONVERSIONS & trusted
    wrappers = _transparent_functions(tree, conversions)
    assignments = [(n.targets[0], n.value) for n in ast.walk(tree)
                   if isinstance(n, ast.Assign) and len(n.targets) == 1]
    assignments += [(n.target, n.value) for n in ast.walk(tree)
                    if isinstance(n, ast.AnnAssign) and n.value is not None]
    assignments.sort(key=lambda item: item[0].lineno)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def scope(node):
        parent = parents.get(node)
        while parent is not None:
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                return id(parent)
            parent = parents.get(parent)
        return None

    owners = {}
    for target, _ in assignments:
        for name in ast.walk(target):
            if isinstance(name, ast.Name):
                owners.setdefault(name.id, set()).add(scope(name))
    known: dict[str, str] = {}
    blocked = {name for name, scopes in owners.items() if len(scopes) > 1}
    supported_stores = {id(n) for target, _ in assignments for n in ast.walk(target)
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    blocked.update(n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
                   and isinstance(n.ctx, (ast.Store, ast.Del)) and id(n) not in supported_stores)
    blocked.update(n.name for n in ast.walk(tree)
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler)) and n.name)
    blocked.update(alias.asname or alias.name.split('.')[0] for node in ast.walk(tree)
                   if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names)
    blocked.update(n.target.id for n in ast.walk(tree)
                   if isinstance(n, (ast.AugAssign, ast.NamedExpr)) and isinstance(n.target, ast.Name))
    ambiguous = set(blocked)

    def infer(value):
        if isinstance(value, ast.Name):
            return known.get(value.id)
        if isinstance(value, ast.IfExp):
            left, right = infer(value.body), infer(value.orelse)
            empty = lambda n: isinstance(n, ast.Constant) and n.value in ('', None)
            if left == right:
                return left
            test = value.test
            index_guard = (isinstance(value.body, ast.Subscript) and infer(value.body.value) == _PARTS
                and isinstance(value.body.slice, ast.Constant) and type(value.body.slice.value) is int
                and isinstance(test, ast.Compare) and len(test.ops) == len(test.comparators) == 1
                and isinstance(test.left, ast.Call) and isinstance(test.left.func, ast.Name)
                and test.left.func.id == 'len' and 'len' in trusted and len(test.left.args) == 1
                and ast.dump(test.left.args[0]) == ast.dump(value.body.value)
                and infer(test.left.args[0]) == _PARTS
                and isinstance(test.comparators[0], ast.Constant)
                and type(test.comparators[0].value) is int
                and ((isinstance(test.ops[0], ast.Gt) and test.comparators[0].value == value.body.slice.value)
                     or (isinstance(test.ops[0], ast.GtE) and test.comparators[0].value == value.body.slice.value + 1)))
            if left and empty(value.orelse) and index_guard:
                return left
        if isinstance(value, ast.Subscript) and infer(value.value) == _PARTS:
            index = value.slice
            if isinstance(index, ast.Constant) and type(index.value) is int and 0 <= index.value < 4:
                return _FIELDS[index.value]
        if isinstance(value, ast.Call):
            func = value.func
            if isinstance(func, ast.Name):
                if func.id == 'input' and 'input' in trusted and not value.args and not value.keywords:
                    return _LINE
                if func.id in (conversions | wrappers) and len(value.args) == 1 and not value.keywords:
                    return infer(value.args[0])
            if isinstance(func, ast.Attribute):
                if (func.attr == 'readline' and isinstance(func.value, ast.Attribute)
                        and isinstance(func.value.value, ast.Name) and func.value.value.id == 'sys'
                        and func.value.attr == 'stdin' and 'sys' in trusted and not value.args and not value.keywords):
                    return _LINE
                whitespace = (not value.args or (len(value.args) == 1
                    and isinstance(value.args[0], ast.Constant) and isinstance(value.args[0].value, str)
                    and set(value.args[0].value) <= set(' \r\n\t')))
                if func.attr in {'strip', 'rstrip', 'lstrip'} and whitespace and not value.keywords:
                    return infer(func.value)
                if (func.attr == 'split' and infer(func.value) == _LINE and len(value.args) == 1
                        and not value.keywords and isinstance(value.args[0], ast.Constant)
                        and value.args[0].value == '|'):
                    return _PARTS
        return None

    def bind(target, value):
        changes = False
        if isinstance(target, ast.Name):
            if value and target.id not in ambiguous:
                previous = known.get(target.id)
                if previous is not None and previous != value:
                    known.pop(target.id)
                    ambiguous.add(target.id)
                    return True
                if previous != value:
                    known[target.id] = value
                    changes = True
        return changes

    def bindings(target, value):
        if isinstance(target, (ast.Tuple, ast.List)):
            if infer(value) == _PARTS and len(target.elts) == 4:
                values = list(_FIELDS)
            elif isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts):
                values = [infer(item) for item in value.elts]
            else:
                values = [None] * len(target.elts)
            return list(zip(target.elts, values))
        return [(target, infer(value))]

    # Unknown/destructive writes invalidate a name and all transitive aliases. Rebuild
    # after invalidation rather than retaining facts inferred before the unsafe write.
    for _ in range(len(assignments) + 1):
        known.clear()
        ambiguous = set(blocked)
        for _ in range(len(assignments) + 1):
            changed = False
            for target, value in assignments:
                for name, role in bindings(target, value):
                    changed |= bind(name, role)
            if not changed:
                break
        invalid = set(ambiguous)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Name) or known.get(node.id) != _PARTS or not isinstance(node.ctx, ast.Load):
                continue
            parent = parents.get(node)
            if (isinstance(parent, ast.Subscript) and parent.value is node and isinstance(parent.ctx, ast.Load)
                    or isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name)
                    and parent.func.id == 'len' and 'len' in trusted
                    and parent.args == [node] and not parent.keywords
                    or isinstance(parent, ast.Assign) and parent.value is node and len(parent.targets) == 1
                    and isinstance(parent.targets[0], (ast.Tuple, ast.List)) and len(parent.targets[0].elts) == 4):
                continue
            # Mutable lists can change positions through writes, aliases or unknown calls.
            invalid.add(node.id)
        for target, value in assignments:
            invalid.update(name.id for name, role in bindings(target, value)
                           if isinstance(name, ast.Name) and name.id in known and role is None)
        # A same-spelled parameter in another scope is not automatically the protocol
        # field. Permit it only when every direct call supplies the inferred same field.
        for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
            calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Name) and n.func.id == function.name]
            for index, parameter in enumerate(function.args.args):
                if parameter.arg not in known:
                    continue
                role = known[parameter.arg]
                if not calls or any(len(call.args) <= index or infer(call.args[index]) != role for call in calls):
                    invalid.add(parameter.arg)
        if invalid <= blocked:
            break
        blocked.update(invalid)
    return {name: role for name, role in known.items() if role in _FIELDS}


def _context_kind(rule: RuleContract) -> str | None:
    text = ' '.join((rule.name, rule.description, rule.condition, rule.expected_behavior)).lower()
    if re.search(r'total(?: amount)?(?: due)?|adding.*balance.*interest', text):
        return 'total'
    if re.search(r'penalty|overdue fee|fixed fee|synthetic.*fee', text):
        return 'penalty'
    if re.search(r'batch|record count|count each|until.*end|end marker', text):
        return 'batch'
    if re.search(r'range|reject.*negative|reject.*above|permitted ranges', text):
        return 'range'
    if re.search(r'validation|non.numeric|missing.*(?:id|field)|non.empty', text):
        return 'input'
    if 'interest' in text and re.search(r'calculat|multipl|round|balance.*rate', text):
        return 'interest'
    return None


def refine_mappings(cobol: str, candidate: str, rules: list[RuleContract]) -> list[RuleContract]:
    """Refine recognized loan-rule mappings from AST structure and rule context.

    Anchors are operation/control-flow lines, not hardcoded line ranges or rule IDs.
    Existing Python hints are replaced only with explicit structural evidence; an
    unsupported rule retains supplied anchors with an explicit unverified limitation.
    """
    tree = ast.parse(candidate, feature_version=(3, 11))
    fields = field_provenance(candidate)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    anchors = {kind: set() for kind in ('input', 'range', 'interest', 'penalty', 'total', 'batch')}
    output_roles: dict[str, str] = {}

    def used_fields(node):
        return {fields[n.id] for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in fields}

    def number(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return True
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'Decimal'
                and len(node.args) == 1 and isinstance(node.args[0], ast.Constant))

    def controls(node):
        result = []
        parent = parents.get(node)
        while parent is not None:
            if isinstance(parent, (ast.If, ast.IfExp)):
                result.append(parent)
            parent = parents.get(parent)
        return result

    def mark(kind, node, with_controls=False):
        anchors[kind].add(node.lineno)
        if with_controls:
            for control in controls(node):
                if used_fields(control.test):
                    anchors[kind].add(control.lineno)

    assignments = [n for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.AnnAssign))]
    for node in assignments:
        value = node.value
        if value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names = [n.id for target in targets for n in ast.walk(target) if isinstance(n, ast.Name)]
        if any(name in fields for name in names):
            mark('input', node)
        roles = used_fields(value)
        if {'balance', 'rate'} <= roles and any(isinstance(n, ast.Mult) for n in ast.walk(value)) and any(isinstance(n, ast.Div) for n in ast.walk(value)):
            mark('interest', node, True)
            output_roles.update({name: 'interest' for name in names})
        days_controls = [control for control in controls(node) if 'days' in used_fields(control.test)]
        if number(value) and days_controls:
            mark('penalty', node, True)
            output_roles.update({name: 'penalty' for name in names})
    # A transparent ternary return is a supported compact penalty implementation.
    for node in ast.walk(tree):
        if (isinstance(node, ast.IfExp) and used_fields(node.test) == {'days'}
                and number(node.body) and number(node.orelse)):
            mark('penalty', node)

    for node in assignments:
        roles = used_fields(node.value) if node.value is not None else set()
        derived = {output_roles[n.id] for n in ast.walk(node.value) if isinstance(n, ast.Name) and n.id in output_roles} if node.value is not None else set()
        if 'balance' in roles and {'interest', 'penalty'} <= derived and any(isinstance(n, ast.Add) for n in ast.walk(node.value)):
            mark('total', node)

    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            rejection = any(isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and n.value.value is False for stmt in node.body for n in ast.walk(stmt))
            comparisons = [n for n in ast.walk(node.test) if isinstance(n, ast.Compare)]
            numeric = [n for n in comparisons if used_fields(n) and any(number(item) for item in [n.left, *n.comparators])]
            if rejection and numeric:
                mark('range', node)
                anchors['range'].update(stmt.lineno for stmt in node.body if isinstance(stmt, ast.Assign))
            elif rejection and (used_fields(node.test) or any(isinstance(n, ast.Constant) and n.value is None for n in ast.walk(node.test))):
                mark('input', node)
                anchors['input'].update(stmt.lineno for stmt in node.body if isinstance(stmt, ast.Assign))
        if isinstance(node, ast.Compare) and any(isinstance(n, ast.Constant) and n.value == 'END' for n in ast.walk(node)):
            mark('batch', node)
        if isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Add) and isinstance(node.value, ast.Constant) and node.value.value == 1:
            # Only count variables displayed in the exact protocol record-count output.
            if isinstance(node.target, ast.Name) and any(isinstance(other, ast.JoinedStr)
                and any(isinstance(part, ast.Constant) and 'RECORDS_PROCESSED|' in str(part.value) for part in other.values)
                and any(isinstance(n, ast.Name) and n.id == node.target.id for n in ast.walk(other)) for other in ast.walk(tree)):
                mark('batch', node)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'print':
            constants = [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
            if any('REJECTED' in text for text in constants):
                mark('input', node)
            if any('BATCH_COMPLETE' in text or 'RECORDS_PROCESSED|' in text for text in constants):
                mark('batch', node)

    result = []
    for rule in rules:
        rule.model_copy(update={'python_lines': ()}).validate_sources(cobol)
        kind = _context_kind(rule)
        lines = tuple(sorted(anchors.get(kind, ())))
        if lines:
            note = f'Automatic AST mapping ({kind}); structural role evidence only, not behavioral equivalence.'
        else:
            lines = rule.python_lines
            note = 'Automatic AST mapping unavailable or ambiguous; supplied Python anchors remain unverified, with no inferred replacements.'
        previous = [n for n in rule.uncertainties if not n.startswith('Automatic AST mapping')]
        updated = rule.model_copy(update={'python_lines': lines,
            'uncertainties': tuple(dict.fromkeys((*previous, note)))})
        updated.validate_sources(cobol, candidate)
        result.append(updated)
    return result
