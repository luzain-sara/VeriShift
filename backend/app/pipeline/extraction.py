"""Deterministic business-rule extraction from the COBOL statement tree. No model is involved.

A rule restates what the source says, with its lines and guards. An executable contract is attached
only for the loan-processing-v1 protocol and only when the data flow leaves one reading: single
writes, signed receiving fields, conjunctive guards, no unsupported control flow. Nothing here is a
proof: the derivation is unreviewed until a person submits the contract, and the original COBOL's
execution remains the oracle."""
from decimal import Decimal, InvalidOperation
import hashlib

from ..projects.dependencies import detect_format, linked_programs
from .cobol_syntax import Program, Statement, parse
from .contracts import is_loan_program
from .line_derivation import derive_line_contracts
from .rule_contracts import CONTRACT

EXTRACTOR = "veriShift-subset-1"  # change when a rule or contract could come out differently
# A response must stay proportionate to its source, whatever the source looks like.
MAX_RULES = 2000
MAX_CALLERS = 20
MAX_EARLIER_WHENS = 20
_ARITHMETIC = ("COMPUTE", "ADD", "SUBTRACT", "MULTIPLY", "DIVIDE")
_INVERSE = {"<": ">=", ">": "<=", "<=": ">", ">=": "<", "=": "<>", "<>": "="}
_MIRROR = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "=": "=", "<>": "<>"}
_FIELDS = ("balance", "rate", "days")
_CAPACITY = {"balance": (9, 2), "rate": (3, 2), "days": (4, 0)}  # minimum integer and decimal digits
_LIMIT = Decimal("999999999.99")


def render(node: dict | None) -> str:
    if node is None:
        return "otherwise"
    if "unknown" in node:
        return f"<unsupported: {node['unknown']}>"
    for key in ("var", "num", "fig"):
        if key in node:
            return node[key]
    if "lit" in node:
        return f'"{node["lit"]}"'
    if "fn" in node:
        return f"FUNCTION {node['fn']}(" + ", ".join(render(a) for a in node["args"]) + ")"
    if "loop" in node:
        return "repeated until " + render(node["loop"])
    operation = node["op"]
    if operation in ("and", "or"):
        return f" {operation.upper()} ".join(f"({render(a)})" if a.get("op") in ("and", "or") else render(a)
                                             for a in node["args"])
    if operation == "not":
        return f"NOT ({render(node['args'][0])})"
    if operation == "negate":
        return f"-({render(node['right'])})"
    if operation == "class":
        return f"{render(node['left'])} IS {node['right']['lit']}"
    return f"{render(node['left'])} {operation} {render(node['right'])}"


def _walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def _variables(*nodes) -> list[str]:
    return list(dict.fromkeys(n["var"] for node in nodes for n in _walk(node) if "var" in n))


def _problems_in(*nodes) -> list[str]:
    return list(dict.fromkeys(n["unknown"] for node in nodes for n in _walk(node) if "unknown" in n))


def _negated(earlier: list) -> list[dict]:
    """What a WHEN branch implies about the branches before it."""
    if len(earlier) > MAX_EARLIER_WHENS:
        return [{"unknown": f"more than {MAX_EARLIER_WHENS} earlier WHEN branches"}]
    return [{"op": "not", "args": [e]} for e in earlier]


def _children(statement: Statement):
    """(guard, statements) pairs below a statement."""
    if statement.verb == "IF":
        yield statement.condition, statement.then
        yield {"op": "not", "args": [statement.condition]}, statement.otherwise
    elif statement.verb == "EVALUATE":
        earlier = []
        for condition, body, _ in statement.whens:
            guards = _negated(earlier)
            if condition is not None:
                guards.append(condition)
                earlier.append(condition)
            yield ({"op": "and", "args": guards} if len(guards) > 1 else guards[0] if guards else None), body
    elif statement.verb == "PERFORM" and statement.then:
        yield {"loop": statement.condition or {"unknown": "loop condition"}}, statement.then


def _sites(program: Program):
    """Every statement with its paragraph and enclosing guards, in source order."""
    def visit(paragraph, statements, guards):
        for statement in statements:
            yield paragraph, statement, guards
            for guard, body in _children(statement):
                yield from visit(paragraph, body, guards if guard is None else (*guards, guard))
    for name, statements, _ in program.paragraphs:
        yield from visit(name, statements, ())


def _actions(statements: list[Statement]) -> list[str]:
    return [s.text for s in statements]


def _rule(kind, paragraph, statement, guards, *, condition=None, actions=(), otherwise=(), line=None, last=None,
          extra=()) -> dict:
    reasons = _problems_in(condition, list(guards), [e for _, e in statement.writes], list(extra))
    first = line or statement.line
    identity = f"{kind}|{paragraph}|{first}|{render(condition)}|{';'.join(actions)}"
    return {
        "id": "X-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12],
        "kind": kind, "paragraph": paragraph, "extraction": "deterministic", "proven": False,
        "condition": condition, "condition_text": None if condition is None else render(condition),
        "guards": [render(g) for g in guards], "actions": list(actions), "otherwise": list(otherwise),
        "variables": list(dict.fromkeys([*_variables(condition, [e for _, e in statement.writes]),
                                         *(n for n, _ in statement.writes)])),
        "lines": list(range(first, (last or statement.end_line) + 1)),
        "semantics": "ambiguous" if reasons else "supported", "reasons": reasons, "contracts": [],
    }


def _flag_move(statement: Statement, flags: set) -> bool:
    return (statement.verb == "MOVE" and len(statement.writes) == 1 and statement.writes[0][0] in flags
            and "lit" in (statement.writes[0][1] or {}))


def _extract_rules(program: Program) -> tuple[list[dict], dict]:
    # A flag is a variable that conditions compare with a literal and that literals are moved into.
    compared = {n["left"]["var"] for _, s, _ in _sites(program) for n in _walk(s.condition)
                if n.get("op") in ("=", "<>") and "var" in n.get("left", {}) and "lit" in n.get("right", {})}
    rules, by_statement = [], {}
    for paragraph, statement, guards in _sites(program):
        verb, made = statement.verb, []
        if verb == "IF":
            branches = [*statement.then, *statement.otherwise]
            comparisons = [n for n in _walk(statement.condition) if n.get("op") in _INVERSE]
            numeric = comparisons and all("num" in n["right"] or "num" in n["left"] for n in comparisons)
            rejects = any(t.kind == "lit" and "REJECT" in t.text.upper() for s in branches for t in s.operands)
            if rejects or any(_flag_move(s, compared) for s in branches):
                kind = "validation"
            elif numeric:
                names = _variables(comparisons)
                ordered = [c for c in comparisons if c["op"] in ("<", ">", "<=", ">=")]
                kind = ("range_constraint" if len(ordered) > 1 and len(names) == 1
                        else "threshold" if ordered else "decision")
            else:
                kind = "decision"
            made = [_rule(kind, paragraph, statement, guards, condition=statement.condition,
                          actions=_actions(statement.then), otherwise=_actions(statement.otherwise))]
        elif verb == "EVALUATE":
            earlier = []
            for condition, body, line in statement.whens:
                before = _negated(earlier)
                made.append(_rule("evaluate_branch", paragraph, statement, (*guards, *before), condition=condition,
                                  actions=_actions(body), line=line,
                                  last=max([line, *(s.end_line for s in body)])))
                if condition is not None:
                    earlier.append(condition)
        elif verb == "PERFORM" and statement.condition is not None:
            made = [_rule("record_processing", paragraph, statement, guards, condition=statement.condition,
                          actions=[f"PERFORM {statement.target}"] if statement.target else _actions(statement.then))]
        elif verb in _ARITHMETIC and statement.writes:
            expressions = [e for _, e in statement.writes if e is not None]
            conversion = any(e.get("fn", "").startswith("NUMVAL") for e in expressions)
            counter = verb == "ADD" and statement.operands and statement.operands[0].text == "1"
            kind = "conversion" if conversion else "record_processing" if counter else "calculation"
            made = [_rule(kind, paragraph, statement, guards, actions=[statement.text])]
        rules.extend(made)
        if made:
            by_statement[id(statement)] = made[0]
    callers: dict[str, list] = {}
    for paragraph, statement, guards in _sites(program):
        if statement.verb == "PERFORM" and statement.target:
            callers.setdefault(statement.target, []).append(
                {"from": paragraph, "line": statement.line, "guards": [render(g) for g in guards]})
    for rule in rules:
        rule["reached_via"] = callers.get(rule["paragraph"], [])[:MAX_CALLERS]
    return rules, by_statement


# ---------- contract derivation for the loan protocol ----------

def _constant(node: dict | None) -> Decimal | None:
    if not node or "num" not in node:
        return None
    try:
        value = Decimal(node["num"])
    except InvalidOperation:
        return None
    return value if value.is_finite() and abs(value) <= _LIMIT else None


def _plain(value: Decimal) -> str:
    return format(value, "f")


class _Flow:
    """Who writes what, and the loan protocol's mapping from variables to fields."""

    def __init__(self, program: Program):
        self.program = program
        self.sites = list(_sites(program))
        self.order = {id(s): i for i, (_, s, _) in enumerate(self.sites)}
        self.written: dict[str, list] = {}
        for paragraph, statement, guards in self.sites:
            for name, expression in statement.writes:
                self.written.setdefault(name, []).append((paragraph, statement, guards, expression))

    def item(self, name: str, *, category: str):
        item = self.program.items.get(name)
        if item is None or item.category != category or item.level not in (1, 77) or item.redefines or item.occurs:
            return None
        return item

    def fields(self) -> tuple[dict, str | None]:
        """{variable: balance|rate|days} through UNSTRING position and NUMVAL."""
        splits = [(s, [n for n, _ in s.writes]) for _, s, _ in self.sites if s.verb == "UNSTRING"]
        if len(splits) != 1:
            return {}, "exactly one UNSTRING is needed to identify the input fields"
        statement, targets = splits[0]
        delimiters = [t.text for t in statement.operands if t.kind == "lit"]
        if delimiters != ["|"] or len(targets) != 4:
            return {}, "the input is not a four-field pipe-delimited record"
        texts = dict(zip(targets[1:], _FIELDS))
        for text in texts:
            if not self.item(text, category="alphanumeric") or any(s.verb not in ("UNSTRING", "MOVE") or (s.verb == "MOVE" and e != {"fig": "SPACES"})
                   for _, s, _, e in self.written[text]):
                return {}, f"{text} is modified after the input is split"
        found = {}
        for name, writes in self.written.items():
            for _, statement, _, expression in writes:
                expression = expression or {}
                argument = expression.get("args", [{}])[0].get("var") if expression.get("fn") == "NUMVAL" \
                    and len(expression.get("args", [])) == 1 else None
                if argument not in texts or statement.verb not in ("COMPUTE", "MOVE") or statement.rounding:
                    continue
                field, item = texts[argument], self.item(name, category="numeric")
                digits, decimals = _CAPACITY[field]
                if len(writes) == 1 and item and item.signed and item.digits >= digits and item.decimals >= decimals:
                    found[name] = field
        if len(set(found.values())) != len(found):
            return {}, "a field is converted into more than one variable"
        return found, None

    def outputs(self) -> tuple[dict, tuple | None, str | None]:
        """{variable: interest|penalty|total} from the SUCCESS result line, and that line's site."""
        lines = [(p, s, g) for p, s, g in self.sites if s.verb == "DISPLAY"
                 and any(t.kind == "lit" and t.text == "|SUCCESS|" for t in s.operands)]
        if len(lines) != 1:
            return {}, None, "exactly one SUCCESS result line is needed"
        statement = lines[0][1]
        start = next(i for i, t in enumerate(statement.operands) if t.text == "|SUCCESS|")
        edits = [t.upper for t in statement.operands[start + 1:] if t.kind == "word" and t.upper in self.program.items]
        if len(edits) != 3:
            return {}, None, "the result line does not show three amounts"
        found = {}
        for edit, output in zip(edits, ("interest", "penalty", "total")):
            writes = self.written.get(edit, [])
            shown = self.item(edit, category="edited")
            source = (writes[0][3] or {}).get("var") if len(writes) == 1 and writes[0][1].verb == "MOVE" else None
            item = self.item(source, category="numeric") if source else None
            if not (shown and item and shown.digits >= 9 and shown.decimals == 2
                    and item.digits >= 9 and item.decimals == 2):
                return {}, None, f"{edit} does not show one two-decimal amount unchanged"
            paragraph, move, guards, _ = writes[0]
            moved_at = self.order[id(move)]
            if (paragraph != lines[0][0] or guards or moved_at >= self.order[id(statement)]
                    or any(w[0] == paragraph and self.order[id(w[1])] > moved_at for w in self.written.get(source, []))):
                return {}, None, f"{edit} may not hold the final value of {source} when it is shown"
            found[source] = output
        return found, lines[0], None

    def gate(self, success: tuple) -> tuple[str | None, str | None]:
        """The paragraph that validates a record, when accepted records alone reach the result."""
        paragraph, _, guards = success
        chain = list(guards)
        calls = [(p, s, g) for p, s, g in self.sites if s.verb == "PERFORM" and s.target == paragraph]
        record = paragraph
        if len(calls) == 1:
            record, chain = calls[0][0], [*calls[0][2], *guards]
        elif calls:
            return None, "the result paragraph has several callers"
        flags = [g["left"]["var"] for g in chain
                 if g.get("op") == "=" and g.get("right") == {"lit": "Y"} and "var" in g.get("left", {})]
        if len(flags) != 1 or len(chain) != 1 or any(s.condition is not None for _, s, _ in calls):
            return None, "the result is not guarded by a single validity flag alone"
        flag = flags[0]
        if not self.item(flag, category="alphanumeric"):
            return None, "the validity flag is not a standalone item"
        writes = self.written.get(flag, [])
        sets = [w for w in writes if w[3] == {"lit": "Y"}]
        if (len(sets) != 1 or sets[0][0] != record or sets[0][2]
                or any(w[1].verb != "MOVE" or w[3] not in ({"lit": "Y"}, {"lit": "N"}) for w in writes)):
            return None, "the validity flag is not set once per record and only cleared afterwards"
        return flag, record

    def owner(self, statement: Statement) -> Statement | None:
        """The IF or EVALUATE that directly contains a statement."""
        for _, candidate, _ in self.sites:
            if candidate.verb in ("IF", "EVALUATE") and any(
                    s is statement for _, body in _children(candidate) for s in body):
                return candidate
        return None

    def conditions(self, guards, fields: dict) -> list[dict] | None:
        """Guards as a conjunction of field comparisons, or None."""
        result = []
        pending = [(g, False) for g in guards]
        while pending:
            guard, negated = pending.pop(0)
            operation = guard.get("op")
            if operation == "not":
                pending.insert(0, (guard["args"][0], not negated))
                continue
            if operation == ("or" if negated else "and"):
                pending = [*((a, negated) for a in guard["args"]), *pending]
                continue
            comparison = self.comparison(guard, fields, negated)
            if comparison is None:
                return None
            result.append(comparison)
        return result

    def comparison(self, node: dict, fields: dict, negated: bool = False) -> dict | None:
        operation = node.get("op")
        if operation not in _INVERSE:
            return None
        if negated:
            operation = _INVERSE[operation]
        left, right = node.get("left", {}), node.get("right", {})
        if "var" not in left:
            left, right, operation = right, left, _MIRROR[operation]
        value = _constant(right)
        if left.get("var") not in fields or value is None or -value.as_tuple().exponent > 4:
            return None
        return {"field": fields[left["var"]], "op": {"=": "==", "<>": "!="}.get(operation, operation),
                "value": _plain(value)}


def _product(node: dict, fields: dict) -> tuple[list[str], Decimal] | None:
    """field * field * ... optionally / a power of ten."""
    divisor = Decimal(1)
    if node.get("op") == "/":
        divisor = _constant(node["right"])
        if divisor is None or divisor <= 0 or divisor.normalize().as_tuple().digits != (1,) or divisor < 1:
            return None
        node = node["left"]
    factors, pending = [], [node]
    while pending:
        part = pending.pop(0)
        if part.get("op") == "*":
            pending = [part["left"], part["right"], *pending]
        elif part.get("var") in fields:
            factors.append(fields[part["var"]])
        else:
            return None
    return (factors, divisor) if 1 <= len(factors) <= 3 else None


def _terms(node: dict, names: dict) -> list[str] | None:
    if node.get("op") == "+":
        left, right = _terms(node["left"], names), _terms(node["right"], names)
        return None if left is None or right is None else left + right
    return [names[node["var"]]] if node.get("var") in names else None


def _derive(program: Program, by_statement: dict) -> list[str]:
    """Attach contracts to rules. Returns why something was not derived."""
    notes: list[str] = []
    if program.unreliable:
        return ["No contract derived; control flow is not fully understood: " + "; ".join(program.unreliable[:5])]
    if program.has_redefines:
        return ["No contract derived; REDEFINES or RENAMES can change variables indirectly."]
    flow = _Flow(program)
    fields, problem = flow.fields()
    if problem or not fields:
        return [f"No contract derived: {problem or 'no input field reaches a suitable signed variable'}."]
    outputs, success, problem = flow.outputs()
    if problem:
        return [f"No contract derived: {problem}."]
    flag, record = flow.gate(success)
    if flag is None:
        return [f"No contract derived: {record}."]
    calculation = success[0]
    if any(s.verb in ("STOP", "GOBACK") for p, s, _ in flow.sites if p in (record, calculation)):
        return ["No contract derived: record processing can stop the program."]
    accepted = {"op": "=", "left": {"var": flag}, "right": {"lit": "Y"}}
    calls = [s for _, s, _ in flow.sites if s.verb == "PERFORM" and s.target == calculation]
    gate_at = flow.order[id(calls[0] if calculation != record else success[1])]
    set_at = next(flow.order[id(s)] for _, s, _, e in flow.written[flag] if e == {"lit": "Y"})
    split_in, split_at = next((p, flow.order[id(s)]) for p, s, _ in flow.sites if s.verb == "UNSTRING")
    if split_in != record:
        return ["No contract derived: the input is not split where the record is validated."]
    converted = {}
    for name in list(fields):
        paragraph, statement, guards, _ = flow.written[name][0]
        converted[name] = flow.order[id(statement)]
        if paragraph != record or any(g != accepted for g in guards) or not split_at < converted[name] < gate_at:
            return [f"No contract derived: {name} is not converted once for every accepted record."]
    if not any(s.verb == "DISPLAY" and any(t.kind == "lit" and t.text.startswith("|REJECTED|") for t in s.operands)
               for _, s, _ in flow.sites):
        return ["No contract derived: no REJECTED result line."]

    def attach(statement: Statement | None, contract: dict, basis: str):
        rule = by_statement.get(id(statement))
        if rule is None:
            return
        value = CONTRACT.validate_python(contract, strict=False).model_dump(mode="json")
        rule["contracts"].append({"contract": value, "provenance": "derived_from_source", "basis": basis})

    # Range rejections: IF <field outside> [OR ...] MOVE "N" TO flag, before the result.
    lower: set[str] = set()
    bounds: dict[str, dict] = {}
    for paragraph, statement, guards in flow.sites:
        if (paragraph != record or statement.verb != "IF" or statement.otherwise or len(statement.then) != 1
                or not set_at < flow.order[id(statement)] < gate_at
                or statement.then[0].writes != [(flag, {"lit": "N"})] or any(g != accepted for g in guards)):
            continue
        parts = statement.condition["args"] if statement.condition.get("op") == "or" else [statement.condition]
        for part in parts:
            found = flow.comparison(part, fields)
            if found is None or found["op"] not in ("<", ">", "<=", ">="):
                continue
            name = next((n for n, f in fields.items() if f == found["field"]), None)
            if name is None or converted[name] > flow.order[id(statement)]:
                continue
            step = Decimal(1) if found["field"] == "days" else Decimal("0.01")
            value = Decimal(found["value"])
            side = "min" if found["op"].startswith("<") else "max"
            if found["op"] == "<=":
                value += step
            elif found["op"] == ">=":
                value -= step
            entry = bounds.setdefault(found["field"], {"statement": statement})
            entry[side] = value if side not in entry else (max if side == "min" else min)(entry[side], value)
    for field, entry in bounds.items():
        low, high = entry.get("min"), entry.get("max")
        if low is not None and high is not None and low > high:
            continue
        if low is not None and low >= 0:
            lower.add(field)
        attach(entry["statement"], {"type": "range_rejection", "field": field,
                                    "min": None if low is None else _plain(low),
                                    "max": None if high is None else _plain(high)},
               f"clearing {flag} rejects the record")

    display = flow.order[id(success[1])]
    for name, output in outputs.items():
        writes = flow.written.get(name, [])
        if not writes or any(w[0] != calculation or flow.order[id(w[1])] > display for w in writes):
            notes.append(f"{name}: written outside the result paragraph or after the result line.")
            continue
        initial = [w for w in writes if not w[2] and w[1].verb == "MOVE" and _constant(w[3]) is not None]
        rest = [w for w in writes if w not in initial]
        constant_moves = [w for w in rest if w[1].verb == "MOVE" and _constant(w[3]) is not None]
        item = program.items[name]

        def representable(value):
            return -value.as_tuple().exponent <= 2 and (item.signed or value >= 0)

        if len(initial) == 1 and len(rest) == 1 and constant_moves:
            _, statement, guards, expression = rest[0]
            when = flow.conditions(guards, fields)
            then, otherwise = _constant(expression), _constant(initial[0][3])
            if (when and len(when) <= 4 and flow.order[id(initial[0][1])] < flow.order[id(statement)]
                    and representable(then) and representable(otherwise)):
                attach(flow.owner(statement), {"type": "conditional_amount", "output": output, "then": _plain(then),
                                               "otherwise": _plain(otherwise), "when": when},
                       f"{name} starts at {_plain(otherwise)} and is changed only under these guards")
                continue
        if not initial and len(rest) == 2 and len(constant_moves) == 2:
            first, second = rest[0][1], rest[1][1]
            owner = flow.owner(first)
            if (owner and owner.verb == "IF" and owner.then == [first] and owner.otherwise == [second]
                    and not next(g for _, s, g in flow.sites if s is owner)):
                when = flow.conditions([owner.condition], fields)
                then, otherwise = _constant(rest[0][3]), _constant(rest[1][3])
                if when and len(when) <= 4 and representable(then) and representable(otherwise):
                    attach(owner, {"type": "conditional_amount", "output": output, "then": _plain(then),
                                   "otherwise": _plain(otherwise), "when": when},
                           f"{name} is set by both branches of this IF")
                    continue
        computes = [w for w in rest if w[1].verb == "COMPUTE"]
        if len(rest) == 1 and computes and len(initial) <= 1:
            _, statement, guards, expression = computes[0]
            when = flow.conditions(guards, fields)
            rounding = {None: "ROUND_DOWN", "TRUNCATION": "ROUND_DOWN",
                        "NEAREST-AWAY-FROM-ZERO": "ROUND_HALF_UP"}.get(statement.rounding)
            product = _product(expression or {}, fields)
            terms = _terms(expression or {}, {**{n: f for n, f in fields.items() if f == "balance"},
                                              **{n: o for n, o in outputs.items() if n != name}})
            if when is not None and len(when) <= 4 and rounding:
                if product and (item.signed or set(product[0]) <= lower):
                    attach(statement, {"type": "rounded_product", "output": output, "factors": product[0],
                                       "divisor": _plain(product[1]), "scale": 2, "rounding": rounding,
                                       "when": when},
                           f"{name} is assigned by this COMPUTE only" + ("" if statement.rounding else
                                                                        "; no ROUNDED means truncation"))
                    continue
                # Source order is execution order only inside one paragraph; inputs were checked above.
                ready = terms and all(w[0] == calculation and flow.order[id(w[1])] < flow.order[id(statement)]
                                      for n in _variables(expression) if n not in fields
                                      for w in flow.written.get(n, []))
                if ready and 2 <= len(terms) <= 3 and len(set(terms)) == len(terms):
                    attach(statement, {"type": "sum", "output": output, "terms": terms, "when": when},
                           f"{name} is assigned by this COMPUTE only")
                    continue
        notes.append(f"{name} ({output}): its assignments do not match a supported contract form.")
    return notes


def _derive_lines(program: Program, rules: list[dict], by_statement: dict) -> list[str]:
    found, notes = derive_line_contracts(program)
    for statement, line, contract, basis in found:
        # The narrowest rule of this statement that covers the line, such as one WHEN branch.
        covering = [r for r in rules if r["lines"] and statement.line <= r["lines"][0] <= line <= r["lines"][-1]]
        rule = min(covering, key=lambda r: len(r["lines"]), default=by_statement.get(id(statement)))
        if rule is None:
            continue
        try:
            value = CONTRACT.validate_python(contract, strict=False).model_dump(mode="json")
        except ValueError:  # one field beyond the contract limits must not discard every rule
            notes.append(f"No contract derived at line {line}: a field or expression exceeds the contract limits.")
            continue
        rule["contracts"].append({"contract": value, "provenance": "derived_from_source", "basis": basis})
    return notes


def _empty(limitation: str) -> dict:
    return {"extractor": EXTRACTOR, "rules": [], "data_items": [], "limitations": [limitation], "unsupported": []}


def _data(program: Program) -> list[dict]:
    return [{"name": i.name, "level": i.level, "line": i.line, "picture": i.picture, "category": i.category,
             "signed": i.signed, "integer_digits": i.digits, "decimal_digits": i.decimals,
             "condition_values": [v for _, v in i.values] if i.level == 88 else [], "parent": i.parent}
            for i in program.items.values()]


def _extract_linked(source: str, programs) -> dict:
    """Each program is read on its own, with the others blanked so that line numbers stay those of the
    whole text. Branch rules are kept; contracts are not derived, since CALLs can change variables."""
    source_format = detect_format(source)[0]
    lines = source.splitlines()
    rules, data, unsupported = [], [], []
    notes = ["No contract derived for linked programs: a CALL can change variables through its parameters."]
    for unit in programs:
        alone = "\n".join(line if unit.start <= n < unit.end else "" for n, line in enumerate(lines, 1))
        try:
            program = parse(alone, source_format)
            found, _ = _extract_rules(program)
        except (RecursionError, ValueError, KeyError, IndexError, StopIteration, AttributeError, TypeError) as error:
            notes.append(f"{unit.name}: extraction failed ({type(error).__name__}); no rules were derived for it.")
            continue
        rules += found
        data += _data(program)
        unsupported += [{"line": line, "construct": f"{unit.name}: {construct}"} for line, construct in program.problems
                        if construct != "CALL"]  # every CALL here names a linked program; the note above covers it
    if len(rules) > MAX_RULES:
        notes.append(f"Only the first {MAX_RULES} of {len(rules)} rules are listed.")
    return {"extractor": EXTRACTOR, "rules": rules[:MAX_RULES], "data_items": data, "limitations": notes,
            "unsupported": unsupported}


def extract(source: str) -> dict:
    """Rules, data constraints and limitations of one (already expanded) program."""
    try:
        programs = linked_programs(source)
        if programs:
            return _extract_linked(source, programs)
        program = parse(source)
        rules, by_statement = _extract_rules(program)
        notes = (_derive(program, by_statement) if is_loan_program(source)
                 else _derive_lines(program, rules, by_statement))
        if len(rules) > MAX_RULES:
            notes.append(f"Only the first {MAX_RULES} of {len(rules)} rules are listed.")
            rules = rules[:MAX_RULES]
    except (RecursionError, ValueError, KeyError, IndexError, StopIteration, AttributeError, TypeError) as error:
        # A parser defect must not break the run or its export; it is reported, never hidden.
        return _empty(f"Extraction failed on this source ({type(error).__name__}); no rules were derived.")
    return {"extractor": EXTRACTOR, "rules": rules, "data_items": _data(program), "limitations": notes,
            "unsupported": [{"line": line, "construct": construct} for line, construct in program.problems]}
