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
    integer_digits: int = Field(ge=1, le=18)
    decimal_digits: int = Field(default=0, ge=0, le=6)
    width: Optional[int] = Field(default=None, ge=1, le=200)


class LineCondition(Contract):
    input: int = Field(ge=1, le=50)
    op: Literal["<", "<=", ">", ">=", "==", "!="]
    value: Number


class Operand(Contract):
    input: Optional[int] = Field(default=None, ge=1, le=50)
    constant: Optional[Number] = None

    @model_validator(mode="after")
    def _one(self):
        if (self.input is None) == (self.constant is None):
            raise ValueError("an operand is exactly one of input or constant")
        return self


class Expression(Contract):
    operation: Literal["value", "sum", "difference", "product"]
    operands: tuple[Operand, ...] = Field(min_length=1, max_length=4)
    divisor: Number = "1"

    @model_validator(mode="after")
    def _shape(self):
        if (self.operation == "value") != (len(self.operands) == 1):
            raise ValueError("'value' takes one operand; other operations take at least two")
        if Decimal(self.divisor) == 0:
            raise ValueError("divisor must not be zero")
        return self


class _LineContract(Contract):
    inputs: tuple[InputSpec, ...] = Field(min_length=1, max_length=8)
    when: tuple[LineCondition, ...] = Field(default=(), max_length=6)
    match: Literal["all", "any"] = "all"

    @model_validator(mode="after")
    def _declared(self):
        lines = [i.line for i in self.inputs]
        used = {c.input for c in self.when}
        for side in (getattr(self, "then", None), getattr(self, "otherwise", None)):
            if isinstance(side, Expression):
                used |= {o.input for o in side.operands if o.input is not None}
        if len(set(lines)) != len(lines) or not used <= set(lines):
            raise ValueError("every input used must be declared once")
        return self


class LineDecision(_LineContract):
    """When the condition holds the output has the line `then`; otherwise the line `otherwise`."""
    type: Literal["line_decision"]
    when: tuple[LineCondition, ...] = Field(min_length=1, max_length=6)
    then: str = Field(min_length=1, max_length=200)
    otherwise: Optional[str] = Field(default=None, min_length=1, max_length=200)


class LineValue(_LineContract):
    """The one output line starting with `label` shows the amount `then` (or `otherwise`)."""
    type: Literal["line_value"]
    label: str = Field(min_length=1, max_length=80)
    then: Expression
    otherwise: Optional[Expression] = None
    integer_digits: int = Field(ge=1, le=18)
    scale: int = Field(ge=0, le=4)
    signed: bool = True
    rounding: Literal["ROUND_HALF_UP", "ROUND_DOWN"] = "ROUND_DOWN"

    @model_validator(mode="after")
    def _guarded(self):
        if self.otherwise is not None and not self.when:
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


def _amount(contract: LineValue, expression: Expression, values: dict) -> Decimal:
    with localcontext() as context:
        context.prec = 60
        operands = [values[o.input] if o.input is not None else Decimal(o.constant) for o in expression.operands]
        value = operands[0]
        for other in operands[1:]:
            value = (value + other if expression.operation == "sum" else
                     value - other if expression.operation == "difference" else value * other)
        value /= Decimal(expression.divisor)
        mode = ROUND_HALF_UP if contract.rounding == "ROUND_HALF_UP" else ROUND_DOWN
        value = value.quantize(Decimal(1).scaleb(-contract.scale), rounding=mode)
    if abs(value) >= Decimal(10) ** contract.integer_digits or (value < 0 and not contract.signed):
        raise OverflowError("result exceeds the modelled receiving field")
    return value


def check(contract, stdin: str, stdout: str) -> Optional[bool]:
    """True/False when the contract speaks about this execution, None when it does not.
    Raises ValueError or OverflowError when the observation is outside what is modelled."""
    values = read_inputs(contract.inputs, stdin)
    if values is None:
        raise ValueError("input outside the modelled subset")
    holds = (any if contract.match == "any" else all)(
        _OPERATORS[c.op](values[c.input], Decimal(c.value)) for c in contract.when) if contract.when else True
    chosen = contract.then if holds else contract.otherwise
    lines = [line.rstrip() for line in stdout.replace("\r\n", "\n").split("\n")]
    if isinstance(contract, LineDecision):
        if chosen is None:  # only the absence of the guarded line is claimed
            return contract.then.rstrip() not in lines
        other = contract.otherwise if holds else contract.then
        return chosen.rstrip() in lines and (other is None or other.rstrip() == chosen.rstrip()
                                             or other.rstrip() not in lines)
    if chosen is None:
        return None
    shown = [line[len(contract.label):].strip() for line in lines if line.startswith(contract.label)]
    if len(shown) > 1:
        raise ValueError("the label appears on several lines")
    wanted = _amount(contract, chosen, values)
    if not shown:
        return False
    if not _NUMERIC.fullmatch(shown[0]):
        raise ValueError("the shown value is not a plain number")
    return Decimal(shown[0]) == wanted
