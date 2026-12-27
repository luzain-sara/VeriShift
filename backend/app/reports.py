"""Versioned, typed report contracts (schema_version "1").

These models describe what the verification engine (Luzain) produces and the
frontend displays. The infrastructure only VALIDATES and STORES them; it does
not compute verdicts, mutation scores or tests.

Compatibility: report payloads WITHOUT schema_version are accepted as legacy
untyped dicts. Payloads WITH schema_version == "1" are validated strictly.
"""
from __future__ import annotations

import warnings
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .schemas import ExecResult, ExecStatus, TestCase

SCHEMA_VERSION = "1"
ExecutionMode = Literal["docker", "mock"]
TestOrigin = Literal["initial", "heldout", "generated", "manual"]
Sha256 = str  # hex digest; length checked by the field constraint below


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _sha(desc: str):
    return Field(..., pattern=r"^[0-9a-f]{64}$", description=desc)


# ---------- differential verification ----------

class OutputDiff(_Strict):
    channel: str = Field(..., description='"stdout" | "stderr" | "exit_code" | "file:<name>"')
    line: Optional[int] = Field(default=None, ge=1)
    expected: str  # from the COBOL reference execution
    actual: str    # from the Python candidate execution


class CaseComparison(_Strict):
    test_case_id: str
    origin: TestOrigin
    # unavailable: the text matches, but it lost bytes that were never recorded, so equality is unknown
    verdict: Literal["match", "mismatch", "cobol_error", "python_error", "infra_error", "truncated", "unavailable"]
    cobol: ExecResult
    python: ExecResult
    diffs: list[OutputDiff] = Field(default_factory=list)
    normalizations_applied: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self):
        if self.verdict == "match" and self.diffs:
            raise ValueError("verdict 'match' cannot carry diffs")
        if self.verdict == "mismatch" and not self.diffs:
            raise ValueError("verdict 'mismatch' requires at least one diff")
        if self.verdict == "match":
            if self.cobol.truncated or self.python.truncated:
                raise ValueError("truncated output cannot be reported as 'match'")
            bad = {ExecStatus.timeout, ExecStatus.infra_error, ExecStatus.compile_error}
            if self.cobol.status in bad or self.python.status in bad:
                raise ValueError("a timeout, infra_error or compile_error execution cannot be a 'match'")
            if self.cobol.status != self.python.status:
                raise ValueError("executions with different statuses cannot be a 'match'")
        return self


class ComparisonPolicy(_Strict):
    exact: bool = True
    allowed_normalizations: list[Literal["strip_trailing_spaces", "crlf_to_lf"]] = Field(default_factory=list)


class VerificationReport(_Strict):
    schema_version: Literal["1"] = SCHEMA_VERSION
    execution_mode: ExecutionMode
    cobol_sha256: Sha256 = _sha("sha256 of the COBOL source executed")
    candidate_sha256: Sha256 = _sha("sha256 of the ACTUAL Python candidate verified")
    policy: ComparisonPolicy = Field(default_factory=ComparisonPolicy)
    total: int = Field(..., ge=0)
    matched: int = Field(..., ge=0)
    mismatched: int = Field(..., ge=0)
    errored: int = Field(..., ge=0)
    cases: list[CaseComparison]

    @model_validator(mode="after")
    def _counts(self):
        if self.total != len(self.cases):
            raise ValueError("total must equal len(cases)")
        if self.matched + self.mismatched + self.errored != self.total:
            raise ValueError("matched + mismatched + errored must equal total")
        if self.matched != sum(c.verdict == "match" for c in self.cases):
            raise ValueError("matched does not agree with case verdicts")
        for c in self.cases:
            bad = set(c.normalizations_applied) - set(self.policy.allowed_normalizations)
            if bad:
                raise ValueError(f"case {c.test_case_id} used normalizations not allowed by policy: {sorted(bad)}")
        return self


# ---------- mutation testing (mutants are TEMPORARY, never the candidate) ----------

class Mutant(_Strict):
    id: str
    operator: str
    rule_ids: list[str] = Field(default_factory=list)
    line: int = Field(..., ge=1)
    col: Optional[int] = Field(default=None, ge=0)
    description: str
    source_sha256: Sha256 = _sha("sha256 of the temporary mutant source")
    status: Literal["killed", "survived", "timeout", "invalid", "suspected_equivalent"]
    killed_by: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _kill(self):
        if self.status == "killed" and not self.killed_by:
            raise ValueError("killed mutant must list killed_by test ids")
        if self.status != "killed" and self.killed_by:
            raise ValueError("only killed mutants may list killed_by")
        return self


class MutationCompleteness(_Strict):
    """Everything that was planned, including what the report's mutant list does not hold."""
    complete: bool            # false: the score does not describe every planned mutant
    limit_reached: bool       # the mutant budget was used up, so planning itself may have been cut short
    planned: int = Field(..., ge=0)
    evaluated: int = Field(..., ge=0)
    killed: int = Field(..., ge=0)
    survived: int = Field(..., ge=0)
    timeout: int = Field(..., ge=0)
    invalid: int = Field(..., ge=0)
    inconclusive: int = Field(..., ge=0)
    untested: int = Field(..., ge=0)
    not_rescored: int = Field(..., ge=0)  # part of evaluated: scored on the earlier tests only
    score_denominator: int = Field(..., ge=0)


class MutationReport(_Strict):
    schema_version: Literal["1"] = SCHEMA_VERSION
    execution_mode: ExecutionMode
    candidate_sha256: Sha256 = _sha("candidate the mutants were derived from")
    total: int = Field(..., ge=0)
    killed: int = Field(..., ge=0)
    survived: int = Field(..., ge=0)
    timeout: int = Field(..., ge=0)
    invalid: int = Field(..., ge=0)
    suspected_equivalent: int = Field(default=0, ge=0)
    score: Optional[float] = Field(default=None, ge=0, le=1)
    mutants: list[Mutant]
    completeness: Optional[MutationCompleteness] = None  # null: not recorded, never to be read as complete

    @model_validator(mode="after")
    def _completeness(self):
        c = self.completeness
        if c is None:
            return self
        if any(getattr(c, k) != getattr(self, k) for k in ("killed", "survived", "timeout", "invalid")) \
                or c.evaluated != self.total or c.score_denominator != self.total - self.invalid:
            raise ValueError("completeness does not agree with the mutant statuses")
        if c.planned != c.evaluated + c.inconclusive + c.untested or c.not_rescored > c.evaluated:
            raise ValueError("completeness counts do not add up")
        if c.complete == bool(c.inconclusive or c.untested or c.not_rescored or c.limit_reached):
            raise ValueError("a partial analysis cannot be marked complete")
        return self

    @model_validator(mode="after")
    def _counts(self):
        from collections import Counter
        c = Counter(m.status for m in self.mutants)
        if self.total != len(self.mutants):
            raise ValueError("total must equal len(mutants)")
        for k in ("killed", "survived", "timeout", "invalid", "suspected_equivalent"):
            if getattr(self, k) != c.get(k, 0):
                raise ValueError(f"{k} count does not agree with mutant statuses")
        denom = self.total - self.invalid
        expected = None if denom == 0 else self.killed / denom
        if (expected is None) != (self.score is None) or (
                expected is not None and abs(expected - self.score) > 1e-9):
            raise ValueError("score must equal killed / (total - invalid), or null when that is 0")
        return self


# ---------- targeted test generation / repair / evidence ----------

class GeneratedTest(_Strict):
    id: str
    target_mutant_ids: list[str] = Field(default_factory=list)
    rule_ids: list[str] = Field(default_factory=list)
    case: TestCase
    cobol_status: ExecStatus      # result of validating the test against the COBOL reference
    kills_target: bool
    accepted: bool
    reason: str

    @model_validator(mode="after")
    def _acc(self):
        if self.accepted and self.cobol_status != ExecStatus.ok:
            raise ValueError("a generated test cannot be accepted unless the COBOL reference ran ok")
        return self


class RepairAttempt(_Strict):
    iteration: int = Field(..., ge=1)
    candidate_sha256: Sha256 = _sha("candidate produced by this repair")
    reason: str
    total: int = Field(..., ge=0)
    matched: int = Field(..., ge=0)
    mismatched: int = Field(..., ge=0)


with warnings.catch_warnings():
    # "construct" is the agreed contract field name; it shadows the deprecated BaseModel.construct().
    warnings.filterwarnings("ignore", message='Field name "construct"')

    class UnsupportedConstruct(_Strict):
        construct: str
        line: Optional[int] = Field(default=None, ge=1)
        note: str = ""




class EvidenceReport(_Strict):
    schema_version: Literal["1"] = SCHEMA_VERSION
    run_id: int
    execution_mode: ExecutionMode
    candidate_sha256: Sha256 = _sha("the ACTUAL candidate this evidence is about")
    verification: Optional[VerificationReport] = None
    mutation: Optional[MutationReport] = None
    generated_tests: list[GeneratedTest] = Field(default_factory=list)
    repairs: list[RepairAttempt] = Field(default_factory=list)
    unsupported_constructs: list[UnsupportedConstruct] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    # Only a human review decides. The engine may never set a final decision.
    final_decision: None = None

    @model_validator(mode="after")
    def _same_candidate(self):
        for name in ("verification", "mutation"):
            r = getattr(self, name)
            if r is not None and r.candidate_sha256 != self.candidate_sha256:
                raise ValueError(f"{name}.candidate_sha256 differs from evidence candidate_sha256")
            if r is not None and r.execution_mode != self.execution_mode:
                raise ValueError(f"{name}.execution_mode differs from evidence execution_mode")
        return self


MODELS = {"verification": VerificationReport, "mutation": MutationReport, "evidence": EvidenceReport}


def validate_versioned(kind: str, payload: Optional[dict]) -> Optional[dict]:
    """Validate a report payload if it declares schema_version; pass legacy dicts through."""
    if payload is None or "schema_version" not in payload:
        return payload
    if payload["schema_version"] != SCHEMA_VERSION:
        raise ValueError(f"unsupported {kind} schema_version {payload['schema_version']!r}")
    return MODELS[kind].model_validate(payload).model_dump(mode="json")
