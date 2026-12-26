"""Executable contracts for programs that ACCEPT one value per input line and DISPLAY results.

They cover what the loan vocabulary cannot: a decision that selects an output line, and a
labelled amount computed or chosen from the inputs. Decimal only; no text is evaluated."""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, localcontext
import operator
import re
from typing import Annotated, Literal, Optional

from pydantic import Field, model_validator

from .contracts import Contract

Number = Annotated[str, Field(pattern=r"^-?[0-9]{1,10}(\.[0-9]{1,4})?$")]
_NUMERIC = re.compile(r"[+-]?[0-9]{1,18}(\.[0-9]{1,6})?")
_OPERATORS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
              "==": operator.eq, "!=": operator.ne}


class InputSpec(Contract):
    """A numeric value read from one input line, with the limits of its receiving fields."""
    line: int = Field(ge=1, le=50)
    integer_digits: int = Field(ge=0, le=18)
    decimal_digits: int = Field(default=0, ge=0, le=6)
    width: Optional[int] = Field(default=None, ge=1, le=200)


class LineCondition(Contract):
    input: int = Field(ge=1, le=50)
    op: Literal["<", "<=", ">", ">=", "==", "!="]
    value: Number


class Storage(Contract):
    """The receiving field of an intermediate result: truncation or rounding happens there."""
    integer_digits: int = Field(ge=0, le=18)
    scale: int = Field(ge=0, le=6)
    signed: bool = True
    rounding: Literal["ROUND_HALF_UP", "ROUND_DOWN"] = "ROUND_DOWN"


class Operand(Contract):
    input: Optional[int] = Field(default=None, ge=1, le=50)
    constant: Optional[Number] = None
    expression: Optional["Expression"] = None

    @model_validator(mode="after")
    def _one(self):
        if sum(v is not None for v in (self.input, self.constant, self.expression)) != 1:
            raise ValueError("an operand is exactly one of input, constant or expression")
        return self


class Expression(Contract):
    operation: Literal["value", "sum", "difference", "product"]
    operands: tuple[Operand, ...] = Field(min_length=1, max_length=8)
    divisor: Number = "1"
    store: Optional[Storage] = None

    @model_validator(mode="after")
    def _shape(self):
        if (self.operation == "value") != (len(self.operands) == 1):
            raise ValueError("'value' takes one operand; other operations take at least two")
        if Decimal(self.divisor) == 0:
            raise ValueError("divisor must not be zero")
        if _size(self) > 40:
            raise ValueError("the expression is too large")
        return self


def _size(expression) -> int:
    return sum(1 + (_size(o.expression) if o.expression else 0) for o in expression.operands)


def _inputs_of(expression) -> set:
    found = set()
    for o in expression.operands:
        if o.input is not None:
            found.add(o.input)
        elif o.expression is not None:
            found |= _inputs_of(o.expression)
    return found


Operand.model_rebuild()


class _LineContract(Contract):
    inputs: tuple[InputSpec, ...] = Field(min_length=1, max_length=8)
    when: tuple[LineCondition, ...] = Field(default=(), max_length=12)
    match: Literal["all", "any"] = "all"
    also: tuple[Annotated[tuple[LineCondition, ...], Field(min_length=1, max_length=8)], ...] = Field(
        default=(), max_length=8)  # further groups, each needing at least one true comparison

    @model_validator(mode="after")
    def _declared(self):
        lines = [i.line for i in self.inputs]
        used = {c.input for c in (*self.when, *(c for group in self.also for c in group))}
        for side in (getattr(self, "then", None), getattr(self, "otherwise", None)):
            if isinstance(side, Expression):
                used |= _inputs_of(side)
        if len(set(lines)) != len(lines) or not used <= set(lines):
            raise ValueError("every input used must be declared once")
        return self


class LineDecision(_LineContract):
    """When the condition holds the output has the line `then`; otherwise the line `otherwise`."""
    type: Literal["line_decision"]
    then: str = Field(min_length=1, max_length=200)
    otherwise: Optional[str] = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _guarded(self):
        if not self.when and not self.also:
            raise ValueError("a decision needs a condition")
        return self


class LineValue(_LineContract):
    """The one output line starting with `label` shows the amount `then` (or `otherwise`)."""
    type: Literal["line_value"]
    label: str = Field(min_length=1, max_length=80)
    then: Expression
    otherwise: Optional[Expression] = None
    integer_digits: int = Field(ge=0, le=18)
    scale: int = Field(ge=0, le=4)
    signed: bool = True
    rounding: Literal["ROUND_HALF_UP", "ROUND_DOWN"] = "ROUND_DOWN"

    @model_validator(mode="after")
    def _guarded(self):
        if self.otherwise is not None and not (self.when or self.also):
            raise ValueError("'otherwise' needs a condition")
        return self


def read_inputs(specs, stdin: str) -> Optional[dict]:
    """None when an input is missing, not a plain number, or would be truncated by COBOL."""
    lines = stdin.replace("\r\n", "\n").split("\n")
    values = {}
    for spec in specs:
        if spec.line > len(lines):
            return None
        raw = lines[spec.line - 1]
        text = raw.strip(" ")
        if (spec.width is not None and len(raw) > spec.width) or not _NUMERIC.fullmatch(text):
            return None
        value = Decimal(text)
        whole, _, fraction = text.lstrip("+-").partition(".")
        if len(whole.lstrip("0")) > spec.integer_digits or len(fraction.rstrip("0")) > spec.decimal_digits:
            return None
        values[spec.line] = value
    return values


def _evaluate(expression: Expression, values: dict) -> Decimal:
    operands = [values[o.input] if o.input is not None else Decimal(o.constant) if o.constant is not None
                else _evaluate(o.expression, values) for o in expression.operands]
    value = operands[0]
    for other in operands[1:]:
        value = (value + other if expression.operation == "sum" else
                 value - other if expression.operation == "difference" else value * other)
    value /= Decimal(expression.divisor)
    return value if expression.store is None else _stored(value, expression.store)


def _stored(value: Decimal, field) -> Decimal:
    mode = ROUND_HALF_UP if field.rounding == "ROUND_HALF_UP" else ROUND_DOWN
    value = value.quantize(Decimal(1).scaleb(-field.scale), rounding=mode)
    if abs(value) >= Decimal(10) ** field.integer_digits or (value < 0 and not field.signed):
        raise OverflowError("result exceeds the modelled receiving field")
    return value


def amount(contract: LineValue, expression: Expression, values: dict) -> Decimal:
    with localcontext() as context:
        context.prec = 60
        return _stored(_evaluate(expression, values), contract)


def holds(contract, values: dict) -> bool:
    def one(c):
        return _OPERATORS[c.op](values[c.input], Decimal(c.value))
    base = (any if contract.match == "any" else all)(map(one, contract.when)) if contract.when else True
    return base and all(any(map(one, group)) for group in contract.also)


def check(contract, stdin: str, stdout: str) -> Optional[bool]:
    """True/False when the contract speaks about this execution, None when it does not.
    Raises ValueError or OverflowError when the observation is outside what is modelled."""
    values = read_inputs(contract.inputs, stdin)
    if values is None:
        raise ValueError("input outside the modelled subset")
    met = holds(contract, values)
    chosen = contract.then if met else contract.otherwise
    lines = [line.rstrip() for line in stdout.replace("\r\n", "\n").split("\n")]
    if isinstance(contract, LineDecision):
        if chosen is None:  # only the absence of the guarded line is claimed
            return contract.then.rstrip() not in lines
        other = contract.otherwise if met else contract.then
        return chosen.rstrip() in lines and (other is None or other.rstrip() == chosen.rstrip()
                                             or other.rstrip() not in lines)
    if chosen is None:
        return None
    shown = [line[len(contract.label):].strip() for line in lines if line.startswith(contract.label)]
    if len(shown) > 1:
        raise ValueError("the label appears on several lines")
    wanted = amount(contract, chosen, values)
    if not shown:
        return False
    if not _NUMERIC.fullmatch(shown[0]):
        raise ValueError("the shown value is not a plain number")
    return Decimal(shown[0]) == wanted
