"""Loan fixture and transcript adapters. No program execution lives here."""
from decimal import Decimal
import re
from typing import Literal

from pydantic import Field, field_validator

from app.schemas import TestCase
from .contracts import Contract, ProtocolSpec, RuleContract


class UnsupportedInput(ValueError):
    pass


class LoanRecord(Contract):
    loan_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,10}$")
    balance: Decimal = Field(ge=0, le=Decimal("499999749.99"), allow_inf_nan=False)
    rate: Decimal = Field(ge=0, le=100, allow_inf_nan=False)
    days: int = Field(strict=True, ge=0, le=9999)

    @field_validator("balance", "rate", mode="before")
    @classmethod
    def exact_decimal(cls, value):
        if isinstance(value, (float, bool)):
            raise ValueError("use Decimal or ordinary decimal text, never float")
        if isinstance(value, str) and not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value):
            raise ValueError("unsupported decimal syntax")
        value = Decimal(value)
        if not value.is_finite() or value.is_signed() or value.as_tuple().exponent < -2:
            raise ValueError("only nonnegative values with at most two decimal places are supported")
        return value

    def wire(self, protocol: ProtocolSpec = ProtocolSpec()) -> str:
        # Frozen Pydantic model_copy updates bypass validation; serialization is a domain boundary.
        record = LoanRecord.model_validate(self.model_dump(warnings=False))
        if record.balance > protocol.max_balance or record.rate > protocol.max_rate or record.days > protocol.max_days:
            raise UnsupportedInput("record exceeds configured conservative domain")
        return f"{record.loan_id}|{record.balance:.2f}|{record.rate:.2f}|{record.days}"


def parse_record(text: str, protocol: ProtocolSpec = ProtocolSpec()) -> LoanRecord:
    parts = text.split("|")
    if len(parts) != 4 or not re.fullmatch(r"[0-9]{1,4}", parts[3]):
        raise UnsupportedInput("expected ID|BALANCE|RATE|integer DAYS without whitespace")
    # Validate lexical widths before Decimal can turn huge strings into numbers.
    if len(parts[1]) > 12 or len(parts[2]) > 6:
        raise UnsupportedInput("numeric field exceeds supported representation")
    record = LoanRecord(loan_id=parts[0], balance=parts[1], rate=parts[2], days=int(parts[3]))
    record.wire(protocol)
    return record


def serialize_records(records: list[LoanRecord], protocol: ProtocolSpec = ProtocolSpec()) -> str:
    if not 1 <= len(records) <= protocol.max_records:
        raise UnsupportedInput("batch must contain 1..max_records records")
    return "\n".join([*(r.wire(protocol) for r in records), protocol.terminator, ""])


def initial_cases(payload: dict, protocol: ProtocolSpec = ProtocolSpec()) -> list[TestCase]:
    cases = []
    seen = set()
    for item in payload["tests"]:
        identifier = item["test_id"]
        if not isinstance(identifier, str) or not identifier or identifier in seen:
            raise ValueError("initial test IDs must be nonempty and unique")
        if item.get("origin") != "initial":
            raise ValueError("only initial development fixtures are permitted")
        parse_record(item["input"], protocol)
        # Preserve fixture text exactly; generated inputs use serialize_records.
        cases.append(TestCase(id=identifier, stdin=item["input"] + "\nEND\n",
                              origin="initial", rule_ids=item["rule_ids"]))
        seen.add(identifier)
    if not cases:
        raise ValueError("initial suite is empty")
    return cases


def rule_contracts(payload: dict, cobol: str) -> list[RuleContract]:
    rules = []
    seen = set()
    for item in payload["rules"]:
        rule = RuleContract(id=item["rule_id"], name=item["name"], description=item["description"],
                            cobol_lines=tuple(item["source_lines"]), variables=tuple(item["variables"]),
                            condition=item["condition"], expected_behavior=item["expected_behavior"],
                            valid_domain=item["valid_domain"], boundaries=tuple(item["boundaries"]))
        rule.validate_sources(cobol)
        if rule.id in seen:
            raise ValueError("duplicate rule IDs")
        seen.add(rule.id)
        rules.append(rule)
    if not rules:
        raise ValueError("rule fixture is empty")
    return rules


class LoanOutput(Contract):
    loan_id: str
    status: Literal["SUCCESS", "REJECTED"]
    interest: Decimal
    penalty: Decimal
    total: Decimal


class LoanTranscript(Contract):
    records: tuple[LoanOutput, ...]
    count: int
    raw: str


def parse_transcript(stdout: str, expected_count: int, protocol: ProtocolSpec = ProtocolSpec()) -> LoanTranscript:
    """Validate the complete LF transcript; parsing never authorizes normalization."""
    if not 0 <= expected_count <= protocol.max_records:
        raise ValueError("invalid expected record count")
    lines = stdout.split("\n")
    if lines[-1] != "" or len(lines) != 2 * expected_count + 4:
        raise ValueError("incomplete or extra transcript output")
    outputs = []
    for index in range(expected_count):
        if lines[index * 2] != protocol.prompt:
            raise ValueError("missing or altered prompt")
        parts = lines[index * 2 + 1].split("|")
        if len(parts) != 6 or parts[0] != "RESULT" or parts[2] not in {"SUCCESS", "REJECTED"}:
            raise ValueError("malformed result")
        if any(not re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}", money) for money in parts[3:]):
            raise ValueError("malformed money output")
        values = [Decimal(money) for money in parts[3:]]
        if any(value > Decimal("999999999.99") for value in values):
            raise ValueError("output exceeds numeric storage capacity")
        if parts[2] == "REJECTED" and any(values):
            raise ValueError("rejected record has nonzero amounts")
        outputs.append(LoanOutput(loan_id=parts[1], status=parts[2], interest=values[0],
                                  penalty=values[1], total=values[2]))
    if lines[-4:-1] != [protocol.prompt, "BATCH_COMPLETE", f"RECORDS_PROCESSED|{expected_count:04d}"]:
        raise ValueError("missing completion, prompt or exact record count")
    return LoanTranscript(records=tuple(outputs), count=expected_count, raw=stdout)
