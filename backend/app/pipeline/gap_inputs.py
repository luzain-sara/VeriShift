"""What each ACCEPT of a program can safely be given, and the constants it is compared with.

Three forms are understood. Anything else is refused with the reason, never approximated:
  number  text converted by FUNCTION NUMVAL into one numeric item (negative only if it is signed)
  digits  ACCEPT straight into an integer item, given exactly as many digits as it holds, so that
          moving the characters and converting them agree
  text    ACCEPT into a character item that is only compared with literals or displayed

Not established without GnuCOBOL, so refused: ACCEPT straight into an item with a decimal point
position, shorter or signed input to a numeric item, and group or table items."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from itertools import islice
import re

from .cobol_syntax import Program
from .extraction import _sites, _walk
from .line_derivation import _item, _nested

_NUMBER = re.compile(r"[+-]?[0-9]{1,18}(\.[0-9]{1,6})?")
_PRINTABLE = re.compile(r"[ -~]*")
_COMPARISONS = {"<", ">", "<=", ">=", "=", "<>"}
_PERMITTED = {"ACCEPT", "DISPLAY", "IF", "EVALUATE", "PERFORM"}  # verbs that leave raw text alone


class RecordInput(ValueError):
    """Input is read in a loop or outside the first paragraph, so it has no fixed line-by-line form."""


@dataclass(frozen=True)
class Field:
    line: int
    kind: str  # "number" | "digits" | "text"
    width: int
    integer_digits: int = 0
    decimal_digits: int = 0
    signed: bool = False

    def value(self, text: str):
        """The value this line stands for, or None when it is not valid for the field."""
        if self.kind == "digits":
            return Decimal(text) if len(text) == self.width and re.fullmatch("[0-9]+", text) else None
        if self.kind == "text":
            return text.rstrip(" ") if len(text) <= self.width and _PRINTABLE.fullmatch(text) else None
        stripped = text.strip(" ")
        if len(text) > self.width or not _NUMBER.fullmatch(stripped):
            return None
        whole, _, fraction = stripped.lstrip("+-").partition(".")
        number = Decimal(stripped)
        if len(whole.lstrip("0")) > self.integer_digits or len(fraction.rstrip("0")) > self.decimal_digits \
                or (number < 0 and not self.signed):
            return None
        return number


def read(fields: list[Field], stdin: str) -> dict | None:
    lines = stdin.replace("\r\n", "\n").split("\n")
    values = {f.line: f.value(lines[f.line - 1]) if f.line <= len(lines) else None for f in fields}
    return None if any(v is None for v in values.values()) else values


def _statements(program: Program):
    return [s for _, statements, _ in program.paragraphs for s, _ in _nested(statements)]


def _inputs(program: Program) -> tuple[list[Field], dict]:
    """(one field per ACCEPT in order, {compared variable: input line})."""
    if not program.paragraphs or program.has_redefines:
        raise ValueError("the input order is not established")
    top, every = program.paragraphs[0][1], _statements(program)
    order = [s for s in top if s.verb == "ACCEPT"]
    if not order or len(order) != sum(s.verb == "ACCEPT" for s in every):
        raise RecordInput("input is read conditionally, repeatedly, outside the first paragraph or not at all")
    if any(len(s.writes) != 1 or any(t.kind == "word" and t.upper == "FROM" for t in s.operands) for s in order):
        raise ValueError("only plain ACCEPT of one variable is supported")
    names = [s.writes[0][0] for s in order]
    if len(set(names)) != len(names):
        raise ValueError("a variable is accepted more than once")
    writes: dict[str, list] = {}
    for statement in every:
        for name, expression in statement.writes:
            writes.setdefault(name, []).append((statement, expression))
    fields, compared = [], {}
    for line, name in enumerate(names, 1):
        item = _item(program, name, "numeric", "alphanumeric")
        if item is None or len(writes[name]) != 1:
            raise ValueError(f"line {order[line - 1].line}: {name} is not a plain item written only by its ACCEPT")
        if item.category == "numeric":
            if item.decimals or not 1 <= item.digits <= 18:
                raise ValueError(f"{name} is accepted directly into a numeric item with decimal places "
                                 "or an unsupported size, whose conversion is not established")
            fields.append(Field(line, "digits", item.digits, item.digits))
            compared[name] = line
            continue
        converted = []
        for statement in every:
            for target, expression in statement.writes:
                arguments = (expression or {}).get("args", [])
                if (expression or {}).get("fn") == "NUMVAL" and len(arguments) == 1 and arguments[0].get("var") == name:
                    converted.append((statement, target))
        users = [s for s in every if s.verb not in _PERMITTED
                 and any(t.kind == "word" and t.upper == name for t in s.operands)]
        if converted:
            statement, target = converted[0]
            number = _item(program, target, "numeric")
            if len(converted) != 1 or users != [statement] or number is None or len(writes[target]) != 1 \
                    or statement.rounding or statement not in top or top.index(order[line - 1]) > top.index(statement):
                raise ValueError(f"line {statement.line}: the NUMVAL conversion of {name} is not a single plain one")
            fields.append(Field(line, "number", item.digits, number.digits, number.decimals, number.signed))
            compared[target] = line
            continue
        if users or program.unreliable:
            raise ValueError(f"{name} is used by {users[0].verb if users else 'an unparsed statement'}, "
                             "so the form of its input is unknown")
        fields.append(Field(line, "text", item.digits))
        compared[name] = line
    return fields, compared


def model(program: Program) -> tuple[list[Field], list[tuple[int, object, int]]]:
    """(fields, [(input line, Decimal or str constant, COBOL line)]). Raises ValueError with the reason."""
    fields, compared = _inputs(program)
    by_line = {f.line: f for f in fields}
    thresholds = []
    for _, statement, _ in _sites(program):
        for condition in (statement.condition, *(c for c, _, _ in statement.whens)):
            for node in _walk(condition):
                if node.get("op") not in _COMPARISONS:
                    continue
                left, right = node.get("left", {}), node.get("right", {})
                if "var" not in left:
                    left, right = right, left
                field = by_line.get(compared.get(left.get("var")))
                if field is None:
                    continue
                if field.kind != "text" and "num" in right:
                    thresholds.append((field.line, Decimal(right["num"]), statement.line))
                elif field.kind == "text" and "lit" in right and field.value(right["lit"]) is not None:
                    thresholds.append((field.line, right["lit"].rstrip(" "), statement.line))
                elif field.kind == "text" and "num" in right:
                    raise ValueError(f"line {statement.line}: characters are compared with a number")
    return fields, list(dict.fromkeys(thresholds))


def _other(field: Field, literals: set) -> str:
    """A valid text equal to none of the compared literals."""
    for letter in "ZQXJ#":
        if (text := letter[:field.width]) not in literals:
            return text
    return ""


def _render(field: Field, value) -> str:
    if field.kind == "text":
        return value
    text = format(value, "f")
    return text.zfill(field.width) if field.kind == "digits" and value == value.to_integral_value() else text


def proposals(program: Program, existing: list[str], limit: int) -> list[tuple[str, str]]:
    """(stdin, why) pairs: boundaries, then pairs of boundaries, then edge values."""
    fields, thresholds = model(program)
    by_line = {f.line: f for f in fields}
    literals = {line: {v for at, v, _ in thresholds if at == line} for line in by_line}
    steps = {f.line: Decimal(1).scaleb(-f.decimal_digits) for f in fields}
    parsed = [v for stdin in existing if (v := read(fields, stdin)) is not None]
    default = {f.line: _other(f, literals[f.line]) if f.kind == "text" else Decimal(1) for f in fields}
    bases = parsed[:2] or [default]
    seen = {tuple(v[f.line] for f in fields) for v in parsed}
    found: list[tuple[str, str]] = []

    def add(values, why):
        key = tuple(values[f.line] for f in fields)
        stdin = "".join(_render(f, values[f.line]) + "\n" for f in fields)
        if key not in seen and len(found) < limit and read(fields, stdin) is not None:
            seen.add(key)
            found.append((stdin, why))

    def around(line, value):
        field = by_line[line]
        if field.kind == "text":
            return (value, _other(field, literals[line]))
        if field.kind == "digits" and value != value.to_integral_value():
            return tuple(value.to_integral_value(rounding=r) for r in (ROUND_FLOOR, ROUND_CEILING))
        return (value, value + steps[line], value - steps[line])

    def beside(line, value, other_line):
        """Beside the boundary; on it too when the partner is text, whose match must meet the exact value."""
        near = around(line, value)
        return near if "text" in (by_line[line].kind, by_line[other_line].kind) else near[1:]

    for base in bases:
        for line, value, at in thresholds:
            for near in around(line, value):
                add(base | {line: near}, f"boundary of input {line} against {value} (COBOL line {at})")
    for index, (a, x, at_a) in enumerate(thresholds):
        for b, y, at_b in thresholds[index + 1:]:
            if a != b:
                for near_a in beside(a, x, b):
                    for near_b in beside(b, y, a):
                        add(bases[0] | {a: near_a, b: near_b},
                            f"combined boundaries of inputs {a} and {b} (COBOL lines {at_a}, {at_b})")
    for base in bases:  # zero, smallest unit, a rounding-sensitive amount, a negative, the largest
        for field in fields:
            if field.kind == "text":
                edges = [*sorted(literals[field.line]), _other(field, literals[field.line]), ""]
            elif field.kind == "digits":
                edges = [Decimal(0), Decimal(1), Decimal(7), Decimal(10) ** field.width - 1]
            else:
                step = steps[field.line]
                edges = [Decimal(0), step, Decimal("100.10"), Decimal(7), -step]
            for value in edges:
                add(base | {field.line: value}, f"edge value for input {field.line}")
    return found


# a number that is a whole delimited field of an input line
_TOKEN = re.compile(r"(?<![^|,; \t])[+-]?[0-9]{1,18}(?:\.[0-9]{1,6})?(?![^|,; \t])")
# around zero, where guards on amounts and counts usually turn; most often distinguishing first
_NEAR_ZERO = ("1.00", "-0.50", "0", "-1", "0.50", "0.01", "-0.01")


def record_variants(program: Program, existing: list[str], limit: int) -> list[tuple[str, str]]:
    """For input that `model` cannot describe (records read in a loop): the existing inputs with numeric
    fields moved to boundaries. These are guesses; only execution of both programs can accept one."""
    constants = sorted({Decimal(node["right"]["num"])
                        for _, statement, _ in _sites(program)
                        for condition in (statement.condition, *(c for c, _, _ in statement.whens))
                        for node in _walk(condition)
                        if node.get("op") in _COMPARISONS and "num" in node.get("right", {})}, reverse=True)
    boundaries = [format(c + d, "f") for c in constants[:8] for d in (0, 1, -1)]
    found: dict[str, str] = {}

    def add(lines, at, changes, why):
        if len(found) >= limit:
            return
        line = lines[at]
        for match, value in sorted(changes, key=lambda c: c[0].start(), reverse=True):
            line = line[:match.start()] + value + line[match.end():]
        stdin = "\n".join([*lines[:at], line, *lines[at + 1:]])
        if stdin not in existing:
            found.setdefault(stdin, why)

    # bounded: large inputs are not varied, and only a few fields of a few records are
    records = list(islice(((lines, at, tokens) for stdin in existing[:3] if len(stdin) <= 2000
                           for lines in [stdin.split("\n")] for at, line in enumerate(lines)
                           if (tokens := list(islice(_TOKEN.finditer(line), 8)))), 3))
    # a small value beside the largest limit still shows in a rounded result
    if constants:
        largest = format(constants[0], "f")
        for lines, at, tokens in records:
            for i, token in enumerate(tokens):
                for j, partner in enumerate(tokens):
                    if i != j:
                        for value in _NEAR_ZERO:
                            add(lines, at, [(token, value), (partner, largest)],
                                f"field {i + 1} at {value} with field {j + 1} at the limit {largest}")
    for lines, at, tokens in records:
        for i, token in enumerate(tokens):
            for value in (*boundaries, *_NEAR_ZERO):
                add(lines, at, [(token, value)], f"field {i + 1} at {value}")
    return list(found.items())
