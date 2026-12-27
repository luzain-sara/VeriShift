"""Derive line contracts from straight-line COBOL: one record per run, one value per ACCEPT.

Anything whose meaning is not unambiguous is left without a contract and reported."""
from decimal import Decimal

from .cobol_syntax import Program, Statement

_ARITHMETIC = ("ADD", "SUBTRACT", "MULTIPLY", "DIVIDE")
_VERBS = {"ACCEPT", "COMPUTE", "MOVE", "IF", "EVALUATE", "DISPLAY", "STOP", "GOBACK", *_ARITHMETIC}
_INVERSE = {"<": ">=", ">": "<=", "<=": ">", ">=": "<", "=": "<>", "<>": "="}
_MIRROR = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "=": "=", "<>": "<>"}
_LIMIT = Decimal("999999999.99")


class _Unsupported(ValueError):
    pass


def _constant(node) -> str | None:
    if not node or "num" not in node:
        return None
    value = Decimal(node["num"])
    if not value.is_finite() or abs(value) > _LIMIT or -value.as_tuple().exponent > 4:
        return None
    return format(value, "f")


def _bodies(statement: Statement):
    if statement.verb == "IF":
        return [statement.then, statement.otherwise]
    if statement.verb == "EVALUATE":
        return [body for _, body, _ in statement.whens]
    return [statement.then, statement.otherwise]


def _nested(statements, path=()):
    """Every statement with its path of (containing statement, branch) pairs."""
    for statement in statements:
        yield statement, path
        for branch, body in enumerate(_bodies(statement)):
            yield from _nested(body, (*path, (id(statement), branch)))


def _exclusive(first, second) -> bool:
    for a, b in zip(first, second):
        if a != b:
            return a[0] == b[0]
    return False


def arithmetic(statement: Statement) -> tuple[str, dict]:
    """(target, expression node) of an ADD, SUBTRACT, MULTIPLY or DIVIDE, in the parser's node shape."""
    tokens = [t for t in statement.operands if not (t.kind == "word" and t.upper == "ROUNDED")]
    groups: list[list] = [[]]
    keywords = []
    for token in tokens:
        if token.kind == "word" and token.upper in ("TO", "FROM", "BY", "INTO", "GIVING"):
            keywords.append(token.upper)
            groups.append([])
        elif token.kind == "num":
            groups[-1].append({"num": token.text})
        elif token.kind == "word":
            groups[-1].append({"var": token.upper})
        else:
            raise _Unsupported(f"{statement.verb} has an unsupported operand")

    def join(operation, parts):
        node = parts[0]
        for part in parts[1:]:
            node = {"op": operation, "left": node, "right": part}
        return node

    giving = keywords[-1:] == ["GIVING"]
    form = keywords[:-1] if giving else keywords
    target = groups[-1]
    sides = groups[:-1] if giving else groups
    verb = statement.verb
    if len(target) != 1 or "var" not in target[0] or any(not g for g in sides) or len(form) > 1:
        raise _Unsupported(f"{verb} is not in a supported form")
    if verb == "ADD" and (form == ["TO"] or (giving and not form)):
        node = join("+", [x for group in sides for x in group])
    elif verb == "SUBTRACT" and form == ["FROM"] and len(sides[1]) == 1:
        node = {"op": "-", "left": sides[1][0], "right": join("+", sides[0])}
    elif verb == "MULTIPLY" and form == ["BY"] and len(sides[0]) == 1 and len(sides[1]) == 1:
        node = {"op": "*", "left": sides[0][0], "right": sides[1][0]}
    elif verb == "DIVIDE" and form in (["INTO"], ["BY"]) and len(sides[0]) == 1 and len(sides[1]) == 1 \
            and (form == ["INTO"] or giving):
        top, bottom = (sides[1][0], sides[0][0]) if form == ["INTO"] else (sides[0][0], sides[1][0])
        node = {"op": "/", "left": top, "right": bottom}
    else:
        raise _Unsupported(f"{verb} is not in a supported form")
    return target[0]["var"], node


def _item(program: Program, name, *categories):
    item = program.items.get(name)
    if item is None or item.category not in categories or item.level not in (1, 77) or item.occurs or item.redefines:
        return None
    return item


def input_model(program: Program) -> tuple[dict, int]:
    """({numeric variable: (top-level index of its NUMVAL, input spec)}, number of ACCEPTs).
    Raises ValueError when the order or meaning of the inputs is not known."""
    if len(program.paragraphs) < 1 or program.has_redefines:
        raise _Unsupported("the input order is not established")
    top = program.paragraphs[0][1]
    every = [s for _, statements, _ in program.paragraphs for s, _ in _nested(statements)]
    order = [s for s in top if s.verb == "ACCEPT"]
    if len(order) != sum(s.verb == "ACCEPT" for s in every):
        raise _Unsupported("input is read conditionally, repeatedly or outside the first paragraph")
    if any(len(s.writes) != 1 or any(t.kind == "word" and t.upper == "FROM" for t in s.operands) for s in order):
        raise _Unsupported("only plain ACCEPT of one variable is supported")
    lines = {s.writes[0][0]: n for n, s in enumerate(order, 1)}
    if len(lines) != len(order):
        raise _Unsupported("a variable is accepted more than once")
    writes: dict[str, list] = {}
    for statement in every:
        for name, expression in statement.writes:
            writes.setdefault(name, []).append((statement, expression))
    found = {}
    for index, statement in enumerate(top):
        for name, expression in statement.writes:
            expression = expression or {}
            arguments = expression.get("args", [])
            raw = arguments[0].get("var") if expression.get("fn") == "NUMVAL" and len(arguments) == 1 else None
            item = _item(program, name, "numeric")
            source = _item(program, raw, "alphanumeric") if raw in lines else None
            if len(writes[name]) == 1 and not statement.rounding and item and item.signed and source \
                    and len(writes[raw]) == 1 and top.index(writes[raw][0][0]) < index:
                found[name] = (index, {"line": lines[raw], "integer_digits": item.digits,
                                       "decimal_digits": item.decimals, "width": source.digits})
    if not found:
        raise _Unsupported("no ACCEPT value reaches a signed numeric variable through NUMVAL")
    return found, len(order)


MAX_NODES = 5_000


class _Line:
    def __init__(self, program: Program):
        if program.unreliable or program.has_redefines or program.problems:
            raise _Unsupported("the program has constructs that are not fully understood")
        if len(program.paragraphs) != 1:
            raise _Unsupported("only single-paragraph, single-record programs are supported")
        self.program = program
        self.spent = 0
        self.top: list[Statement] = program.paragraphs[0][1]
        self.every = list(_nested(self.top))
        if any(t.kind == "word" and t.upper in ("ADVANCING", "UPON")
               for s, _ in self.every if s.verb == "DISPLAY" for t in s.operands):
            raise _Unsupported("DISPLAY with ADVANCING or UPON changes what reaches each output line")
        other = sorted({s.verb for s, _ in self.every if s.verb not in _VERBS})
        if other:
            raise _Unsupported("unsupported statements: " + ", ".join(other))
        if any(s.verb in ("STOP", "GOBACK") for s, _ in self.every if not self.top or s is not self.top[-1]):
            raise _Unsupported("the program can stop before its last statement")
        self.inputs, _ = input_model(program)
        # {name: [(top-level index, statement, expression node, path)]}
        self.writes: dict[str, list] = {}
        for index, outer in enumerate(self.top):
            for statement, path in _nested([outer]):
                if statement.verb in _ARITHMETIC:
                    written = [arithmetic(statement)]
                else:
                    written = statement.writes
                for name, expression in written:
                    self.writes.setdefault(name, []).append((index, statement, expression, path))
        from .extraction import _sites  # extraction imports this module
        self.guards = {id(s): guards for _, s, guards in _sites(program)}

    def item(self, name, *categories):
        return _item(self.program, name, *categories)

    def storage(self, name: str, statement: Statement) -> dict:
        item = self.item(name, "numeric")
        if item is None or item.decimals > 6:
            raise _Unsupported(f"{name} is not a plain numeric item")
        if statement.verb in _ARITHMETIC:
            rounded = any(t.kind == "word" and t.upper == "ROUNDED" for t in statement.operands)
            if any(t.kind == "word" and t.upper in ("MODE", "SIZE", "REMAINDER") for t in statement.operands):
                raise _Unsupported(f"{statement.verb} uses an unsupported option")
        else:
            if statement.rounding not in (None, "TRUNCATION", "NEAREST-AWAY-FROM-ZERO"):
                raise _Unsupported(f"{name} is rounded in an unsupported way")
            rounded = statement.rounding == "NEAREST-AWAY-FROM-ZERO"
        return {"integer_digits": item.digits, "scale": item.decimals, "signed": item.signed,
                "rounding": "ROUND_HALF_UP" if rounded else "ROUND_DOWN"}

    def spend(self) -> None:
        """Items that reuse each other expand exponentially, so the whole program has one budget."""
        self.spent += 1
        if self.spent > MAX_NODES:
            raise _Unsupported("the arithmetic is too large to derive a contract from")

    def operand(self, node, at: int, used: dict, depth: int) -> dict:
        self.spend()
        name = node.get("var")
        if name is None:
            constant = _constant(node)
            if constant is not None:
                return {"constant": constant}
            if node.get("op") in ("+", "-", "*"):
                return {"expression": self.expression(node, at, used, depth)}
            raise _Unsupported("an operand is neither a value nor supported arithmetic")
        if name in self.inputs and self.inputs[name][0] < at:
            spec = self.inputs[name][1]
            used[spec["line"]] = spec
            return {"input": spec["line"]}
        return {"expression": self.value(name, at, used, depth + 1)}

    def value(self, name: str, before: int, used: dict, depth: int = 0) -> dict:
        """The stored value of a variable set only by unconditional statements before `before`."""
        earlier = [w for w in self.writes.get(name, []) if w[0] < before]
        if not earlier and (declared := self.declared(name)):
            return declared
        if depth > 5 or not earlier or any(w[3] for w in earlier):
            raise _Unsupported(f"the value of {name} is not established")
        index, statement, node, _ = earlier[-1]
        if statement.verb not in ("COMPUTE", "MOVE", *_ARITHMETIC) or not node:
            raise _Unsupported(f"{name} is not set by MOVE or arithmetic")
        return self.expression(node, index, used, depth) | {"store": self.storage(name, statement)}

    def declared(self, name: str) -> dict | None:
        """The VALUE of a numeric item, which holds until the first statement that writes it."""
        item = self.item(name, "numeric")
        if item is None or len(item.values) != 1:
            return None
        kind, text = item.values[0]
        number = _constant({"num": "0" if kind == "fig" and text.startswith("ZERO") else text if kind == "num" else ""})
        if number is None:
            return None
        return {"operation": "value", "operands": [{"constant": number}], "divisor": "1"}

    def expression(self, node, at: int, used: dict, depth: int = 0) -> dict:
        divisor = "1"
        if node.get("op") == "/":
            divisor = _constant(node["right"])
            if divisor is None or Decimal(divisor) <= 0:
                raise _Unsupported("division by a non-constant")
            node = node["left"]
        operation = {"+": "sum", "-": "difference", "*": "product"}.get(node.get("op"))
        if operation is None:
            return {"operation": "value", "operands": [self.operand(node, at, used, depth)], "divisor": divisor}
        if operation == "difference":
            parts = [node["left"], node["right"]]
        else:
            parts, pending = [], [node]
            while pending:  # linear, and charged: a long expression is untrusted input
                self.spend()
                part = pending.pop()
                if part.get("op") == node["op"]:
                    pending += [part["right"], part["left"]]
                else:
                    parts.append(part)
        return {"operation": operation, "operands": [self.operand(p, at, used, depth) for p in parts],
                "divisor": divisor}

    def comparison(self, node, negated: bool, at: int, used: dict) -> dict:
        operation, left, right = node.get("op"), node.get("left", {}), node.get("right", {})
        if operation not in _INVERSE:
            raise _Unsupported("a condition is not made of comparisons")
        if negated:
            operation = _INVERSE[operation]
        if "var" not in left:
            left, right, operation = right, left, _MIRROR[operation]
        value = _constant(right)
        if left.get("var") not in self.inputs or self.inputs[left["var"]][0] >= at or value is None:
            raise _Unsupported("a condition does not compare an input with a constant")
        spec = self.inputs[left["var"]][1]
        used[spec["line"]] = spec
        return {"input": spec["line"], "op": {"=": "==", "<>": "!="}.get(operation, operation), "value": value}

    def clauses(self, node, at: int, used: dict, negated: bool = False) -> list[list[dict]]:
        """A conjunction of OR-groups."""
        operation = node.get("op")
        if operation == "not":
            return self.clauses(node["args"][0], at, used, not negated)
        if operation in ("and", "or"):
            parts = [self.clauses(a, at, used, negated) for a in node["args"]]
            if (operation == "and") != negated:
                return [clause for part in parts for clause in part]
            if any(len(part) != 1 for part in parts):
                raise _Unsupported("a condition mixes AND and OR too deeply")
            return [[c for part in parts for c in part[0]]]
        return [[self.comparison(node, negated, at, used)]]

    def condition(self, guards, at: int, used: dict) -> dict:
        clauses = [clause for guard in guards for clause in self.clauses(guard, at, used)]
        if len(clauses) == 1:
            return {"when": clauses[0], "match": "any" if len(clauses[0]) > 1 else "all", "also": []}
        return {"when": [c[0] for c in clauses if len(c) == 1], "match": "all",
                "also": [c for c in clauses if len(c) > 1]}

    def literals(self):
        return [t.text for s, _ in self.every if s.verb == "DISPLAY" for t in s.operands if t.kind == "lit"]

    def only_literal(self, statement: Statement) -> str:
        tokens = statement.operands
        if len(tokens) != 1 or tokens[0].kind != "lit" or not tokens[0].text \
                or self.literals().count(tokens[0].text) != 1:
            raise _Unsupported("a branch does not only display one literal shown nowhere else")
        return tokens[0].text

    def decisions(self, outer: Statement, index: int):
        """Literal lines displayed under conditions: (line, contract) pairs."""
        then, other = outer.then, outer.otherwise
        if any(s.verb == "DISPLAY" and s.operands[:1] and s.operands[0].kind != "lit" for s, _ in self.every):
            raise _Unsupported("a displayed variable could print the same line as a branch")
        if outer.verb == "IF" and len(then) == 1 and len(other) == 1 and then[0].verb == other[0].verb == "DISPLAY":
            used: dict = {}
            condition = self.condition([outer.condition], index, used)
            yield outer.line, {"type": "line_decision", "inputs": list(used.values()), **condition,
                               "then": self.only_literal(then[0]), "otherwise": self.only_literal(other[0])}
            return
        for statement, path in _nested([outer]):
            if statement.verb == "DISPLAY" and path:
                used = {}
                condition = self.condition(self.guards[id(statement)], index, used)
                yield statement.line, {"type": "line_decision", "inputs": list(used.values()), **condition,
                                       "then": self.only_literal(statement), "otherwise": None}

    def shown(self, statement: Statement, index: int):
        """DISPLAY "LABEL" variable: (linked statement, line, contract) triples."""
        label, variable = statement.operands[0].text, statement.operands[1].upper
        if sum(text.startswith(label) or label.startswith(text) for text in self.literals() if text) != 1:
            raise _Unsupported(f"the label {label!r} is not unique")
        item = self.item(variable, "alphanumeric", "numeric", "edited")
        if item is None:
            raise _Unsupported(f"{variable} is not an elementary item")
        source, shown_at = variable, index
        writes = self.writes.get(variable, [])
        if item.category == "edited" and len(writes) == 1 and not writes[0][3] and writes[0][1].verb == "MOVE" \
                and (writes[0][2] or {}).get("var") not in (None, *self.inputs):
            source, shown_at = writes[0][2]["var"], writes[0][0]
        writes = self.writes.get(source, [])
        target = self.item(source, "alphanumeric", "numeric", "edited")
        if not writes or target is None or max(w[0] for w in writes) >= shown_at or shown_at > index:
            raise _Unsupported(f"{variable} may not hold its final value when it is shown")
        if source != variable and (item.digits < target.digits or item.decimals != target.decimals
                                   or (target.signed and not item.signed)):
            raise _Unsupported(f"{variable} may not show all of {source}")
        if target.category not in ("numeric", "alphanumeric") or target.decimals > 4:
            raise _Unsupported(f"{source} is not a plain item")

        conditional = [w for w in writes if w[3]]
        if not conditional:  # straight-line arithmetic
            if target.category != "numeric":
                raise _Unsupported(f"{source} is constant")
            used: dict = {}
            value = self.value(source, shown_at, used)
            if not used:
                raise _Unsupported(f"{source} does not depend on an input")
            store = value.pop("store")
            yield writes[-1][1], writes[-1][1].line, {
                "type": "line_value", "label": label, "inputs": list(used.values()), "then": value,
                "integer_digits": store["integer_digits"], "scale": store["scale"], "signed": store["signed"],
                "rounding": store["rounding"]}
            return

        owners = {w[0] for w in conditional}
        initial = [w for w in writes if not w[3]]
        if len(owners) != 1 or len(initial) > 1 or any(w[0] >= min(owners) for w in initial) \
                or any(not _exclusive(a[3], b[3]) for i, a in enumerate(conditional) for b in conditional[i + 1:]):
            at_lines = ", ".join(str(w[1].line) for w in writes)
            raise _Unsupported(f"{source}: its assignments (lines {at_lines}) do not form one set of exclusive branches")
        at = owners.pop()
        owner = self.top[at]
        changed_here = {name for name, ws in self.writes.items() if any(w[0] == at for w in ws)}

        def amount(write, used):
            node = write[2]
            if write[1].verb not in ("COMPUTE", "MOVE", *_ARITHMETIC) or not node:
                raise _Unsupported(f"{source} is not set by MOVE or arithmetic")
            if write[3] and _names(node) & (changed_here - {source}):
                raise _Unsupported(f"{source} depends on a value changed inside the same statement")
            value = self.expression(node, write[0], used)
            return value | {"store": self.storage(source, write[1])}  # MOVE truncates, ROUNDED rounds

        def text(write):
            node = write[2] or {}
            if write[1].verb != "MOVE" or "lit" not in node:
                raise _Unsupported(f"{source} is not set from a literal")
            return (label + node["lit"][:target.digits].ljust(target.digits)).rstrip()

        # IF/ELSE, or an earlier value that one branch of an IF changes: one contract states both outcomes.
        def direct(write, branch):
            return owner.verb == "IF" and write[3] == ((id(owner), branch),)

        pair, declared = None, None
        if not initial and len(conditional) == 2 and direct(conditional[0], 0) and direct(conditional[1], 1):
            pair = conditional
        elif len(conditional) == 1 and (direct(conditional[0], 0) or direct(conditional[0], 1)):
            if initial:
                verbs = ("MOVE",) if target.category == "alphanumeric" else ("MOVE", "COMPUTE", *_ARITHMETIC)
                rounds = {self.storage(source, w[1])["rounding"] for w in (conditional[0], initial[0])
                          if w[1].verb != "MOVE"} if target.category == "numeric" else set()
                if initial[0][1].verb in verbs and len(rounds) < 2:
                    pair = [conditional[0], initial[0]]
            elif target.category == "numeric" and (declared := self.declared(source)):
                pair = [conditional[0], None]
        if target.category == "alphanumeric":
            lines = [text(w) for w in writes]
            if len(set(lines)) != len(lines):
                raise _Unsupported(f"{source}: two branches show the same text")
        for write in ([pair[0]] if pair else conditional):
            used = {}
            guards = self.guards[id(write[1])]  # negated for a statement in the ELSE branch
            condition = self.condition(guards, at, used)
            if target.category == "alphanumeric":
                yield owner, write[1].line, {
                    "type": "line_decision", "inputs": list(used.values()), **condition, "then": text(write),
                    "otherwise": text(pair[1]) if pair else None}
                continue
            first = amount(write, used)
            second = (declared or amount(pair[1], used)) if pair else None
            stores = [self.storage(source, w[1]) for w in (pair or [write]) if w and w[1].verb != "MOVE"]
            if len({s["rounding"] for s in stores}) > 1:
                raise _Unsupported(f"{source}: branches round differently")
            if not used:
                raise _Unsupported(f"{source} does not depend on an input")
            yield owner, write[1].line, {
                "type": "line_value", "label": label, "inputs": list(used.values()), **condition,
                "then": first, "otherwise": second, "integer_digits": target.digits, "scale": target.decimals,
                "signed": target.signed, "rounding": stores[0]["rounding"] if stores else "ROUND_DOWN"}


def _names(node: dict) -> set:
    if "var" in node:
        return {node["var"]}
    found = set()
    for key in ("left", "right"):
        if key in node:
            found |= _names(node[key])
    return found


def derive_line_contracts(program: Program) -> tuple[list[tuple], list[str]]:
    """((statement, source line, contract, basis) tuples, reasons for what was not derived)."""
    try:
        line = _Line(program)
    except ValueError as error:
        return [], [f"No contract derived: {error}."]
    found, notes = [], []
    for index, statement in enumerate(line.top):
        tokens = statement.operands
        try:
            if statement.verb in ("IF", "EVALUATE") and any(
                    s.verb == "DISPLAY" for s, _ in _nested([statement])):
                made = [(statement, at, contract, "these conditions choose the displayed line")
                        for at, contract in line.decisions(statement, index)]
            elif statement.verb == "DISPLAY" and len(tokens) == 2 and tokens[0].kind == "lit" \
                    and tokens[0].text and tokens[1].kind == "word":
                made = [(owner, at, contract, f"the line labelled {tokens[0].text!r} shows this assignment")
                        for owner, at, contract in line.shown(statement, index)]
            else:
                continue
            found.extend(made)
        except ValueError as error:
            notes.append(f"No contract derived at line {statement.line}: {error}.")
    return found, notes
