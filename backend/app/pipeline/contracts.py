"""Internal contracts; public execution/report types remain owned by Rachana."""
from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
import hashlib
import math
import re
from threading import Lock
import time
from typing import Literal, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas import ExecuteRequest, ExecuteResponse, ExecResult, Run, RunResultsUpdate, TestCase
from app.reports import (GeneratedTest, MutationReport, UnsupportedConstruct,
                         VerificationReport, ComparisonPolicy, CaseComparison, TestOrigin)


def source_sha256(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProtocolSpec(Contract):
    name: Literal["loan-processing-v1"] = "loan-processing-v1"
    source_format: Literal["free"] = "free"
    fields: tuple[str, ...] = ("ID", "BALANCE", "RATE", "DAYS")
    field_widths: tuple[Literal[10], Literal[20], Literal[12], Literal[10]] = (10, 20, 12, 10)
    input_line_width: Literal[120] = 120
    decimal_places: Literal[2] = 2
    rounding: Literal["ROUND_HALF_UP"] = "ROUND_HALF_UP"
    delimiter: Literal["|"] = "|"
    terminator: Literal["END"] = "END"
    prompt: Literal["ENTER RECORD: ID|BALANCE|RATE|DAYS"] = "ENTER RECORD: ID|BALANCE|RATE|DAYS"
    max_records: int = Field(default=9999, ge=1, le=9999)
    max_balance: Decimal = Field(default=Decimal("499999749.99"), ge=0, le=Decimal("499999749.99"))
    max_rate: Decimal = Field(default=Decimal("100.00"), ge=0, le=100)
    max_days: int = Field(default=9999, ge=0, le=9999)
    uncertainties: tuple[str, ...] = (
        "EOF without END, malformed numeric syntax, fractional days and field truncation unsupported",
        "Numeric overflow and representation-edge semantics require real COBOL validation",
    )

    @field_validator("fields")
    @classmethod
    def fixed_fields(cls, value):
        if value != ("ID", "BALANCE", "RATE", "DAYS"):
            raise ValueError("loan field order is fixed")
        return value


class GenericProtocol(Contract):
    """Any other line-oriented program. The COBOL itself defines the input and output."""
    name: Literal["stdin-stdout-v1"] = "stdin-stdout-v1"
    uncertainties: tuple[str, ...] = (
        "Outside loan-processing-v1, input and output behaviour is checked only on the supplied test cases",
        "Numeric overflow, truncation and representation semantics require real COBOL validation",
    )


def is_loan_program(cobol_source: str) -> bool:
    """A source without a PROCEDURE DIVISION is not a program and keeps the v1 (loan) handling."""
    return (ProtocolSpec().prompt in cobol_source
            or not re.search(r"\bPROCEDURE\s+DIVISION\b", cobol_source, re.IGNORECASE))


def protocol_for(cobol_source: str) -> "ProtocolSpec | GenericProtocol":
    return ProtocolSpec() if is_loan_program(cobol_source) else GenericProtocol()


class RuleContract(Contract):
    id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    cobol_lines: tuple[int, ...] = Field(min_length=1)
    python_lines: tuple[int, ...] = ()
    name: str = ""
    variables: tuple[str, ...] = ()
    condition: str
    expected_behavior: str
    valid_domain: str = ""
    boundaries: tuple[str, ...] = ()
    uncertainties: tuple[str, ...] = ()

    @field_validator("cobol_lines", "python_lines", mode="before")
    @classmethod
    def ordered_lines(cls, value):
        value = tuple(value)
        if any(type(n) is not int or n < 1 for n in value) or tuple(sorted(set(value))) != value:
            raise ValueError("line numbers must be positive, sorted and unique")
        return value

    def validate_sources(self, cobol: str, python: str | None = None) -> None:
        if max(self.cobol_lines) > len(cobol.splitlines()):
            raise ValueError(f"{self.id}: COBOL mapping outside source")
        if self.python_lines and (python is None or max(self.python_lines) > len(python.splitlines())):
            raise ValueError(f"{self.id}: Python mapping outside source")

    def public_metadata(self) -> dict:
        return {"id": self.id, "description": self.description, "cobol_lines": list(self.cobol_lines)}


class Modernization(Contract):
    explanation: str = Field(min_length=1)
    candidate: str = Field(min_length=1, max_length=500_000)
    rules: tuple[RuleContract, ...]
    unsupported_constructs: tuple[UnsupportedConstruct, ...] = ()
    uncertainties: tuple[str, ...] = ()

    def validate_sources(self, cobol: str) -> None:
        if len({rule.id for rule in self.rules}) != len(self.rules):
            raise ValueError("duplicate rule IDs")
        for rule in self.rules:
            rule.validate_sources(cobol, self.candidate)
        for item in self.unsupported_constructs:
            if item.line is not None and item.line > len(cobol.splitlines()):
                raise ValueError("unsupported construct outside source")


class MutationArtifacts(Contract):
    report: MutationReport
    sources: dict[str, str]
    unresolved: tuple[str, ...] = ()
    # The frozen report only holds scored mutants; these say what it leaves out.
    inconclusive: tuple[str, ...] = ()       # executed, but not scoreable (infrastructure, truncation)
    untested: tuple[str, ...] = ()           # planned, never executed
    not_rescored: tuple[str, ...] = ()       # scored on the earlier tests only
    crashed: dict[str, tuple[str, ...]] = {}  # invalid because of a runtime failure, and on which tests
    limit_reached: bool = False               # the mutant budget may have cut planning short

    @model_validator(mode="after")
    def source_integrity(self):
        ids = [m.id for m in self.report.mutants]
        if len(set(ids)) != len(ids) or set(ids) != set(self.sources):
            raise ValueError("one source required per unique mutant ID")
        for mutant in self.report.mutants:
            if source_sha256(self.sources[mutant.id]) != mutant.source_sha256:
                raise ValueError(f"{mutant.id}: mutant hash mismatch")
        return self

    def validate_candidate(self, candidate: str) -> None:
        if source_sha256(candidate) != self.report.candidate_sha256:
            raise ValueError("mutation report belongs to a different candidate")
        if candidate in self.sources.values():
            raise ValueError("unchanged candidate is not a mutant")


class TestWitness(Contract):
    __test__ = False
    case_id: str
    cobol: ExecResult
    candidate: ExecResult
    mutants: dict[str, ExecResult]

    @model_validator(mode="after")
    def consistent(self):
        results = [self.cobol, self.candidate, *self.mutants.values()]
        if any(r.test_case_id != self.case_id for r in results):
            raise ValueError("witness case IDs differ")
        if len({r.execution_mode for r in results}) != 1:
            raise ValueError("mixed execution provenance")
        return self


class GapResult(Contract):
    cases: tuple[TestCase, ...]
    generated_tests: tuple[GeneratedTest, ...]
    witnesses: tuple[TestWitness, ...] = ()
    remaining_gaps: tuple[str, ...] = ()

    @model_validator(mode="after")
    def evidence_required(self):
        cases = {c.id: c for c in self.cases}
        witnesses = {w.case_id: w for w in self.witnesses}
        if len(cases) != len(self.cases) or len(witnesses) != len(self.witnesses):
            raise ValueError("duplicate case or witness IDs")
        if len({g.id for g in self.generated_tests}) != len(self.generated_tests):
            raise ValueError("duplicate generated-test IDs")
        for generated in self.generated_tests:
            if generated.id != generated.case.id:
                raise ValueError("generated-test ID must equal case ID")
            if generated.accepted:
                witness = witnesses.get(generated.id)
                if generated.case.origin != "generated" or cases.get(generated.id) != generated.case:
                    raise ValueError("accepted generated case missing from strengthened suite")
                if witness is None or witness.cobol.status != "ok" or witness.cobol.truncated:
                    raise ValueError("accepted case requires complete successful COBOL evidence")
                if generated.cobol_status != witness.cobol.status:
                    raise ValueError("generated status differs from execution evidence")
                targets = set(generated.target_mutant_ids)
                if not targets or not targets <= witness.mutants.keys():
                    raise ValueError("target execution evidence missing")
                checked = [witness.candidate, *(witness.mutants[t] for t in targets)]
                if any(r.truncated or r.status in {"timeout", "infra_error", "compile_error"} for r in checked):
                    raise ValueError("incomplete distinguishing evidence")
                def observable(result):
                    return (result.status, result.exit_code, result.stdout, result.stderr, result.output_files,
                            result.undecoded_sha256 or {})
                if not any(observable(witness.candidate) != observable(witness.mutants[t]) for t in targets):
                    raise ValueError("claimed distinguishing test has identical target outputs")
                if not generated.kills_target:
                    raise ValueError("accepted targeted test must distinguish a target")
        return self


class BudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class Budget:
    max_api_calls: int = 8
    max_tokens: int = 40_000
    max_executions: int = 500
    max_mutants: int = 40
    max_proposals: int = 30
    max_repairs: int = 2
    wall_seconds: float = 600.0
    case_timeout: float = 10.0
    clock: Callable[[], float] = field(default=time.monotonic, repr=False, compare=False)
    _used: dict[str, int] = field(default_factory=dict, init=False, repr=False, compare=False)
    _lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)
    _started: float = field(init=False, repr=False)

    def __post_init__(self):
        for key in ("api_calls", "tokens", "executions", "mutants", "proposals", "repairs"):
            value = getattr(self, "max_" + key)
            if type(value) is not int or value < 0:
                raise ValueError(f"max_{key} must be a nonnegative integer")
        if not math.isfinite(self.wall_seconds) or self.wall_seconds <= 0:
            raise ValueError("wall_seconds must be finite and positive")
        if not math.isfinite(self.case_timeout) or not 0 < self.case_timeout <= 60:
            raise ValueError("case_timeout must be in (0, 60]")
        object.__setattr__(self, "_started", self.clock())

    def tokens_left(self) -> int:
        return self.max_tokens - self._used.get("tokens", 0)

    def remaining_seconds(self) -> float:
        remaining = self.wall_seconds - (self.clock() - self._started)
        if remaining <= 0:
            raise BudgetExceeded("wall-time budget exhausted")
        return remaining

    def reserve(self, *, api_calls: int = 0, tokens: int = 0, executions: int = 0,
                mutants: int = 0, proposals: int = 0, repairs: int = 0) -> None:
        amounts = dict(api_calls=api_calls, tokens=tokens, executions=executions,
                       mutants=mutants, proposals=proposals, repairs=repairs)
        with self._lock:
            self.remaining_seconds()
            for name, amount in amounts.items():
                if type(amount) is not int or amount < 0:
                    raise ValueError("reservations must be nonnegative integers")
                if self._used.get(name, 0) + amount > getattr(self, "max_" + name):
                    raise BudgetExceeded(f"{name} budget exhausted")
            for name, amount in amounts.items():
                self._used[name] = self._used.get(name, 0) + amount

    def timeout(self) -> float:
        return min(self.case_timeout, self.remaining_seconds())

    @property
    def used(self) -> dict[str, int]:
        with self._lock:
            return dict(self._used)


ResponseT = TypeVar("ResponseT", bound=BaseModel)


@runtime_checkable
class GeminiGateway(Protocol):
    def generate(self, prompt: str, schema: type[ResponseT], *, budget: Budget,
                 max_tokens: int) -> ResponseT: ...


# Set by the pipeline to hear of each program result as soon as it exists: (language, result).
# Called in the thread that called the executor, never from a pool thread.
ON_RESULT: ContextVar = ContextVar('on_result', default=None)


@runtime_checkable
class Executor(Protocol):
    def __call__(self, request: ExecuteRequest, *, budget: Budget) -> ExecuteResponse: ...


@runtime_checkable
class RunStore(Protocol):
    def get(self, run_id: int) -> Run: ...
    def update(self, run_id: int, update: RunResultsUpdate) -> Run: ...


class Modernizer(Protocol):
    def __call__(self, cobol_source: str, protocol: ProtocolSpec,
                 rule_context: list[RuleContract], *, gemini: GeminiGateway,
                 budget: Budget) -> Modernization: ...


class Comparator(Protocol):
    def __call__(self, cobol: ExecResult, python: ExecResult, *, origin: TestOrigin,
                 policy: ComparisonPolicy) -> CaseComparison: ...


class Verifier(Protocol):
    def __call__(self, cobol_source: str, candidate: str, cases: list[TestCase], *,
                 execute: Executor, policy: ComparisonPolicy, budget: Budget) -> VerificationReport: ...


class Mutator(Protocol):
    def __call__(self, candidate: str, rules: list[RuleContract], cases: list[TestCase], *,
                 baseline: VerificationReport, execute: Executor, policy: ComparisonPolicy,
                 budget: Budget) -> MutationArtifacts: ...


class GapEngine(Protocol):
    def __call__(self, cobol_source: str, candidate: str, mutations: MutationArtifacts,
                 cases: list[TestCase], rules: list[RuleContract], protocol: ProtocolSpec, *,
                 gemini: GeminiGateway, execute: Executor, policy: ComparisonPolicy,
                 budget: Budget) -> GapResult: ...
