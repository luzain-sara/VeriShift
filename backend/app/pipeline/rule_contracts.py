"""A small, restricted vocabulary of executable rule contracts and its interpreter.

No text is ever evaluated as code. Arithmetic is Decimal only. A contract proposed by Gemini is a
suggestion: only one a person submitted under their name is used as an expectation. Evaluation
reads outputs that the executor already recorded; it runs nothing."""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, localcontext
import json
import operator
import re
from typing import Annotated, Literal, Optional, Union

from pydantic import Field, TypeAdapter, model_validator

from .adapters import parse_transcript
from .contracts import Budget, Contract, GeminiGateway, ProtocolSpec
from .intelligence import _prompt
from . import line_contracts
from .line_contracts import LineDecision, LineValue

Number = Annotated[str, Field(pattern=r"^-?[0-9]{1,10}(\.[0-9]{1,4})?$")]  # strings only: no floats
InputField = Literal["balance", "rate", "days"]
OutputField = Literal["interest", "penalty", "total"]
MAX_AMOUNT = Decimal("999999999.99")  # PIC 9(9)V99; truncation above this is not modelled
_OPERATORS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
              "==": operator.eq, "!=": operator.ne}


class Condition(Contract):
    field: InputField
    op: Literal["<", "<=", ">", ">=", "==", "!="]
    value: Number

    def holds(self, inputs: dict) -> bool:
        return _OPERATORS[self.op](inputs[self.field], Decimal(self.value))


class RangeRejection(Contract):
    """A record outside [min, max] is REJECTED. accept_inside also requires SUCCESS inside it."""
    type: Literal["range_rejection"]
    field: InputField
    min: Optional[Number] = None
    max: Optional[Number] = None
    accept_inside: bool = False

    @model_validator(mode="after")
    def _bounds(self):
        if self.min is None and self.max is None:
            raise ValueError("a range needs min or max")
        if self.min is not None and self.max is not None and Decimal(self.min) > Decimal(self.max):
            raise ValueError("min exceeds max")
        return self


class ConditionalAmount(Contract):
    """For accepted records: output == then when every condition holds, else `otherwise`."""
    type: Literal["conditional_amount"]
    when: tuple[Condition, ...] = Field(min_length=1, max_length=4)
    output: OutputField
    then: Number
    otherwise: Optional[Number] = None


class RoundedProduct(Contract):
    """For accepted records: output == product(factors) / divisor, at `scale` places."""
    type: Literal["rounded_product"]
    output: OutputField
    factors: tuple[InputField, ...] = Field(min_length=1, max_length=3)
    divisor: Number = "1"
    scale: int = Field(default=2, ge=0, le=4)
    rounding: Literal["ROUND_HALF_UP", "ROUND_DOWN"]
    when: tuple[Condition, ...] = Field(default=(), max_length=4)  # says nothing unless all hold

    @model_validator(mode="after")
    def _divisor(self):
        if Decimal(self.divisor) == 0:
            raise ValueError("divisor must not be zero")
        return self


class Sum(Contract):
    """For accepted records: output == sum of the terms, two places, half up."""
    type: Literal["sum"]
    output: OutputField
    terms: tuple[Literal["balance", "interest", "penalty"], ...] = Field(min_length=2, max_length=3)
    when: tuple[Condition, ...] = Field(default=(), max_length=4)


ExecutableContract = Annotated[Union[RangeRejection, ConditionalAmount, RoundedProduct, Sum,
                                     LineDecision, LineValue],
                               Field(discriminator="type")]
CONTRACT = TypeAdapter(ExecutableContract)


def expected_output(contract, inputs: dict, outputs: Optional[dict] = None) -> Optional[dict]:
    """What the contract requires of this record; None when it says nothing about it.
    `outputs` supplies interest/penalty for sums. Raises OverflowError outside modelled precision."""
    if isinstance(contract, RangeRejection):
        value = inputs[contract.field]
        outside = ((contract.min is not None and value < Decimal(contract.min))
                   or (contract.max is not None and value > Decimal(contract.max)))
        if outside:
            return {"status": "REJECTED"}
        return {"status": "SUCCESS"} if contract.accept_inside else None
    if isinstance(contract, ConditionalAmount):
        if all(c.holds(inputs) for c in contract.when):
            return {contract.output: Decimal(contract.then)}
        return None if contract.otherwise is None else {contract.output: Decimal(contract.otherwise)}
    if not all(c.holds(inputs) for c in contract.when):
        return None
    with localcontext() as context:
        context.prec = 60
        if isinstance(contract, RoundedProduct):
            value = Decimal(1)
            for name in contract.factors:
                value *= inputs[name]
            value /= Decimal(contract.divisor)
            mode = ROUND_HALF_UP if contract.rounding == "ROUND_HALF_UP" else ROUND_DOWN
            scale = contract.scale
        else:
            available = inputs | (outputs or {})
            if any(t not in available for t in contract.terms):
                return None
            value, mode, scale = sum(available[t] for t in contract.terms), ROUND_HALF_UP, 2
        if abs(value) > MAX_AMOUNT:
            raise OverflowError("result exceeds the modelled receiving field")
        return {contract.output: value.quantize(Decimal(1).scaleb(-scale), rounding=mode)}


def parse_inputs(stdin: str) -> Optional[list[dict]]:
    """Records of a loan-protocol input, including rejection cases; None when outside the subset
    (non-numeric text, more than two decimals, fractional days, missing END)."""
    lines = stdin.split("\n")
    if "END" not in lines:
        return None
    records = []
    for line in lines[:lines.index("END")]:
        parts = line.split("|")
        if (len(parts) != 4 or not re.fullmatch(r"[A-Za-z0-9_-]{1,10}", parts[0])
                or not re.fullmatch(r"-?[0-9]{1,9}(\.[0-9]{1,2})?", parts[1])
                or not re.fullmatch(r"-?[0-9]{1,3}(\.[0-9]{1,2})?", parts[2])
                or not re.fullmatch(r"-?[0-9]{1,4}", parts[3])):
            return None
        records.append({"loan_id": parts[0], "balance": Decimal(parts[1]), "rate": Decimal(parts[2]),
                        "days": Decimal(parts[3])})
    return records


def evaluate(contract, observations: list[tuple[str, str, object]]) -> dict:
    """observations: (case id, stdin, recorded ExecResult)."""
    applied, violated, unsupported = 0, [], []
    for case_id, stdin, result in observations:
        if isinstance(contract, (LineDecision, LineValue)):
            try:
                if result.status != "ok" or result.truncated:
                    raise ValueError("unusable observation")
                held = line_contracts.check(contract, stdin, result.stdout)
                if held is not None:
                    applied += 1
                    if not held:
                        violated.append(case_id)
            except (ValueError, OverflowError):
                unsupported.append(case_id)
            continue
        records = parse_inputs(stdin)
        try:
            if records is None or result.status != "ok" or result.truncated:
                raise ValueError("unusable observation")
            outputs = parse_transcript(result.stdout.replace("\r\n", "\n"), len(records), ProtocolSpec()).records
            for record, output in zip(records, outputs):
                seen = output.model_dump()
                if not isinstance(contract, RangeRejection) and seen["status"] != "SUCCESS":
                    continue
                wanted = expected_output(contract, record, {k: seen[k] for k in ("interest", "penalty")})
                if wanted is None:
                    continue
                applied += 1
                if any(seen[k] != v for k, v in wanted.items()):
                    violated.append(case_id)
        except (ValueError, OverflowError):
            unsupported.append(case_id)
    return {"records_checked": applied, "violating_cases": list(dict.fromkeys(violated)),
            "unsupported_cases": unsupported}


def rule_status(reference: dict, candidate: dict) -> str:
    if reference["violating_cases"]:
        return "reference_contradicts_contract"
    if candidate["violating_cases"]:
        return "candidate_violates_contract"
    if not reference["records_checked"] or not candidate["records_checked"]:
        return "not_exercised"
    return "consistent_on_tested_inputs"


class _Suggestion(Contract):
    rule_id: str
    contract_json: str = Field(max_length=1000)


class ContractSuggestions(Contract):
    proposals: tuple[_Suggestion, ...] = Field(default=(), max_length=20)


def suggest_contracts(cobol_source: str, rules: list[dict], *, gemini: GeminiGateway,
                      budget: Budget) -> tuple[list[dict], list[dict]]:
    """Ask Gemini for contracts. Returns (valid suggestions, rejected ones). None is trusted."""
    answer = gemini.generate(_prompt(
        "For each rule that fits one of the supplied contract schemas exactly, return its rule_id and "
        "contract_json: one JSON object matching that schema, with numbers as strings. Leave out any "
        "rule that does not fit; do not approximate. These are suggestions for human review.",
        {"cobol_source": cobol_source, "rules": rules, "contract_schema": CONTRACT.json_schema()}),
        ContractSuggestions, budget=budget, max_tokens=24000)
    known = {r.get("id") for r in rules}
    valid, rejected = [], []
    for item in answer.proposals:
        try:
            if item.rule_id not in known:
                raise ValueError("unknown rule")
            contract = CONTRACT.validate_python(json.loads(item.contract_json), strict=False)
            valid.append({"rule_id": item.rule_id, "contract": contract.model_dump(mode="json")})
        except (ValueError, TypeError):
            rejected.append({"rule_id": item.rule_id[:100], "reason": "not a valid supported contract"})
    return valid, rejected
