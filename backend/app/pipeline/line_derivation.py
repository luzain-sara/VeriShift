"""Derive line contracts from straight-line COBOL: one record per run, one value per ACCEPT.

Anything whose meaning is not unambiguous is left without a contract and reported."""
from decimal import Decimal

from .cobol_syntax import Program, Statement

_VERBS = {"ACCEPT", "COMPUTE", "MOVE", "IF", "DISPLAY", "STOP", "GOBACK"}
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


def _nested(statements):
    for statement in statements:
        yield statement
        yield from _nested(statement.then)
        yield from _nested(statement.otherwise)


class _Line:
    def __init__(self, program: Program):
        if program.unreliable or program.has_redefines or program.problems:
            raise _Unsupported("the program has constructs that are not fully understood")
        if len(program.paragraphs) != 1:
            raise _Unsupported("only single-paragraph, single-record programs are supported")
        self.program = program
        self.top: list[Statement] = program.paragraphs[0][1]
        every = list(_nested(self.top))
        other = sorted({s.verb for s in every if s.verb not in _VERBS})
        if other:
            raise _Unsupported("unsupported statements: " + ", ".join(other))
        if any(s.verb in ("STOP", "GOBACK") for s in every if not self.top or s is not self.top[-1]):
            raise _Unsupported("the program can stop before its last statement")
        if any(s.verb == "ACCEPT" and s not in self.top for s in every):
            raise _Unsupported("input is read conditionally")
        self.writes: dict[str, list] = {}
        for index, statement in enumerate(self.top):
            for inner in _nested([statement]):
                for name, expression in inner.writes:
                    self.writes.setdefault(name, []).append((index, inner, expression))
        self.inputs = self._inputs()
        if not self.inputs:
            raise _Unsupported("no ACCEPT value reaches a signed numeric variable through NUMVAL")

    def item(self, name, *categories):
        item = self.program.items.get(name)
        if item is None or item.category not in categories or item.level not in (1, 77) or item.occurs:
            return None
        return item

    def _inputs(self) -> dict:
        """{numeric variable: (index where converted, input spec)}."""
        order = [s for s in self.top if s.verb == "ACCEPT"]
        if any(len(s.writes) != 1 or any(t.kind == "word" and t.upper == "FROM" for t in s.operands) for s in order):
            raise _Unsupported("only plain ACCEPT of one variable is supported")
        lines = {s.writes[0][0]: n for n, s in enumerate(order, 1)}
        if len(lines) != len(order):
            raise _Unsupported("a variable is accepted more than once")
        found = {}
        for name, writes in self.writes.items():
            index, statement, expression = writes[0]
            expression = expression or {}
            arguments = expression.get("args", [])
            raw = arguments[0].get("var") if expression.get("fn") == "NUMVAL" and len(arguments) == 1 else None
            item = self.item(name, "numeric")
            source = self.item(raw, "alphanumeric") if raw in lines else None
            if (len(writes) == 1 and statement is self.top[index] and not statement.rounding and item and item.signed
                    and source and len(self.writes[raw]) == 1 and self.writes[raw][0][0] < index):
                found[name] = (index, {"line": lines[raw], "integer_digits": item.digits,
                                       "decimal_digits": item.decimals, "width": source.digits})
        return found

    def operand(self, node, at: int, used: dict) -> dict:
        name = node.get("var")
        if name in self.inputs and self.inputs[name][0] < at:
            spec = self.inputs[name][1]
            used[spec["line"]] = spec
            return {"input": spec["line"]}
        constant = _constant(node)
        if constant is None:
            raise _Unsupported("an operand is neither an input nor a constant")
        return {"constant": constant}

    def condition(self, node, at: int, used: dict) -> tuple[list, str]:
        match = "any" if node.get("op") == "or" else "all"
        joiner = "or" if match == "any" else "and"
        parts, pending = [], [node]
        while pending:
            part = pending.pop(0)
            if part.get("op") == joiner:
                pending = [*part["args"], *pending]
                continue
            operation, left, right = part.get("op"), part.get("left", {}), part.get("right", {})
            if operation not in _INVERSE:
                raise _Unsupported("a condition is not a conjunction or disjunction of comparisons")
            if "var" not in left:
                left, right, operation = right, left, _MIRROR[operation]
            value = _constant(right)
            if left.get("var") not in self.inputs or value is None:
                raise _Unsupported("a condition does not compare an input with a constant")
            operand = self.operand(left, at, used)
            parts.append({"input": operand["input"], "op": {"=": "==", "<>": "!="}.get(operation, operation),
                          "value": value})
        return parts, match

    def expression(self, node, at: int, used: dict) -> dict:
        divisor = "1"
        if node.get("op") == "/":
            divisor = _constant(node["right"])
            if divisor is None or Decimal(divisor) <= 0:
                raise _Unsupported("division by a non-constant")
            node = node["left"]
        operation = {"+": "sum", "-": "difference", "*": "product"}.get(node.get("op"))
        if operation is None:
            return {"operation": "value", "operands": [self.operand(node, at, used)], "divisor": divisor}
        if operation == "difference":
            parts = [node["left"], node["right"]]
        else:
            parts, pending = [], [node]
            while pending:
                part = pending.pop(0)
                if part.get("op") == node["op"]:
                    pending = [part["left"], part["right"], *pending]
                else:
                    parts.append(part)
        return {"operation": operation, "operands": [self.operand(p, at, used) for p in parts], "divisor": divisor}

    def assignment(self, name: str):
        """(statement to link, when, match, then write, otherwise write, inputs used, last index)."""
        writes = self.writes.get(name, [])
        used: dict = {}
        if len(writes) == 1 and writes[0][1] is self.top[writes[0][0]]:
            return writes[0][1], [], "all", writes[0], None, used, writes[0][0]
        if len(writes) == 2:
            index = writes[1][0]
            owner = self.top[index]
            if owner.verb == "IF" and owner.then == [writes[1][1]] and not owner.otherwise \
                    and writes[0][1] is self.top[writes[0][0]] and writes[0][1].verb == "MOVE":
                when, match = self.condition(owner.condition, index, used)
                return owner, when, match, writes[1], writes[0], used, index
            if owner.verb == "IF" and owner.then == [writes[0][1]] and owner.otherwise == [writes[1][1]]:
                when, match = self.condition(owner.condition, index, used)
                return owner, when, match, writes[0], writes[1], used, index
        raise _Unsupported(f"{name}: its assignments do not form a single value or IF/ELSE choice")

    def literals(self):
        return [t.text for s in _nested(self.top) if s.verb == "DISPLAY" for t in s.operands if t.kind == "lit"]

    def decision(self, statement: Statement, index: int):
        """IF ... DISPLAY "A" ELSE DISPLAY "B"."""
        def line(body):
            if not body:
                return None
            tokens = body[0].operands
            if len(body) != 1 or body[0].verb != "DISPLAY" or len(tokens) != 1 or tokens[0].kind != "lit" \
                    or self.literals().count(tokens[0].text) != 1:
                raise _Unsupported("a branch does not only display one literal shown nowhere else")
            return tokens[0].text
        used: dict = {}
        when, match = self.condition(statement.condition, index, used)
        then, otherwise = line(statement.then), line(statement.otherwise)
        if then is None:
            raise _Unsupported("the IF branch displays nothing")
        return {"type": "line_decision", "inputs": list(used.values()), "when": when, "match": match,
                "then": then, "otherwise": otherwise}

    def shown(self, statement: Statement, index: int):
        """DISPLAY "LABEL" variable."""
        label, variable = statement.operands[0].text, statement.operands[1].upper
        if sum(text.startswith(label) or label.startswith(text) for text in self.literals() if text) != 1:
            raise _Unsupported(f"the label {label!r} is not unique")
        item = self.item(variable, "alphanumeric", "numeric", "edited")
        if item is None:
            raise _Unsupported(f"{variable} is not an elementary item")
        source, edited = variable, None
        writes = self.writes.get(variable, [])
        if item.category == "edited" and len(writes) == 1 and writes[0][1] is self.top[writes[0][0]] \
                and writes[0][1].verb == "MOVE" and (writes[0][2] or {}).get("var") not in (None, *self.inputs):
            source, edited = writes[0][2]["var"], item
        owner, when, match, then, otherwise, used, last = self.assignment(source)
        if last >= index or (edited and not last < writes[0][0] < index):
            raise _Unsupported(f"{variable} may not hold its final value when it is shown")
        value_item = self.item(source, "alphanumeric", "numeric", "edited")
        if value_item is None:
            raise _Unsupported(f"{source} is not an elementary item")
        if value_item.category == "alphanumeric":
            def text(write):
                expression = write[2] or {}
                if write[1].verb != "MOVE" or "lit" not in expression:
                    raise _Unsupported(f"{source} is not set from a literal")
                return (label + expression["lit"][:value_item.digits].ljust(value_item.digits)).rstrip()
            if not when:
                raise _Unsupported(f"{source} is constant")
            return owner, {"type": "line_decision", "inputs": list(used.values()), "when": when, "match": match,
                           "then": text(then), "otherwise": text(otherwise)}
        if value_item.category != "numeric" or value_item.decimals > 4:
            raise _Unsupported(f"{source} is not a plain numeric item")
        if edited and (edited.digits < value_item.digits or edited.decimals != value_item.decimals
                       or (value_item.signed and not edited.signed)):
            raise _Unsupported(f"{variable} may not show all of {source}")

        def amount(write):
            position, inner, expression = write
            if inner.verb not in ("COMPUTE", "MOVE") or not expression:
                raise _Unsupported(f"{source} is not set by COMPUTE or MOVE")
            return self.expression(expression, position, used), inner

        first, assigned = amount(then)
        second = amount(otherwise) if otherwise else (None, None)
        computes = [s for s in (assigned, second[1]) if s is not None and s.verb == "COMPUTE"]
        roundings = {s.rounding for s in computes}
        if len(roundings) > 1 or not roundings <= {None, "TRUNCATION", "NEAREST-AWAY-FROM-ZERO"}:
            raise _Unsupported(f"{source} is rounded in an unsupported way")
        if not used:
            raise _Unsupported(f"{source} does not depend on an input")
        return owner, {"type": "line_value", "label": label, "inputs": list(used.values()), "when": when,
                       "match": match, "then": first, "otherwise": second[0],
                       "integer_digits": value_item.digits, "scale": value_item.decimals,
                       "signed": value_item.signed,
                       "rounding": "ROUND_HALF_UP" if roundings == {"NEAREST-AWAY-FROM-ZERO"} else "ROUND_DOWN"}


def derive_line_contracts(program: Program) -> tuple[list[tuple[Statement, dict, str]], list[str]]:
    """((statement, contract, basis) triples, reasons for what was not derived)."""
    try:
        line = _Line(program)
    except _Unsupported as error:
        return [], [f"No contract derived: {error}."]
    found, notes = [], []
    for index, statement in enumerate(line.top):
        tokens = statement.operands
        try:
            if statement.verb == "IF" and any(s.verb == "DISPLAY" for s in statement.then):
                found.append((statement, line.decision(statement, index),
                              "the branches of this IF choose the displayed line"))
            elif statement.verb == "DISPLAY" and len(tokens) == 2 and tokens[0].kind == "lit" \
                    and tokens[0].text and tokens[1].kind == "word":
                owner, contract = line.shown(statement, index)
                found.append((owner, contract, f"the line labelled {tokens[0].text!r} shows this assignment"))
        except _Unsupported as error:
            notes.append(f"No contract derived at line {statement.line}: {error}.")
    return found, notes
