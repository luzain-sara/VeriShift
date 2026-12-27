"""Shared API contracts. Changes here must be agreed with Luzain and Vaishnavi
(see docs/ARCHITECTURE.md, "API contracts")."""
from datetime import datetime
from enum import Enum
from typing import Literal, Optional
from pydantic import BaseModel, Field


class Language(str, Enum):
    cobol = "cobol"
    python = "python"


class ExecStatus(str, Enum):
    ok = "ok"                      # exited 0
    runtime_error = "runtime_error"  # non-zero exit
    compile_error = "compile_error"  # COBOL compile failed
    timeout = "timeout"
    infra_error = "infra_error"    # docker missing / image missing / etc.


class TestCase(BaseModel):
    __test__ = False  # not a pytest class
    id: str
    stdin: str = ""
    # Input files placed in the working dir, name -> text content.
    files: dict[str, str] = Field(default_factory=dict)
    # Output files to read back after execution.
    output_files: list[str] = Field(default_factory=list)
    # --- v1 additive metadata (optional; ignored by the executor) ---
    origin: Optional[Literal["initial", "heldout", "generated", "manual"]] = None
    rule_ids: list[str] = Field(default_factory=list)
    description: Optional[str] = None


class ExecuteRequest(BaseModel):
    language: Language
    source: str = Field(..., max_length=500_000)
    test_cases: list[TestCase] = Field(..., min_length=1, max_length=500)
    timeout_seconds: Optional[float] = Field(default=None, gt=0, le=60)
    # v1: "isolated" (default) = one fresh container per test case.
    # Batch mode compiles COBOL once, then executes each test case in its own
    # isolated container.
    mode: Literal["isolated", "batch"] = "isolated"


class ExecResult(BaseModel):
    test_case_id: str
    status: ExecStatus
    exit_code: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    output_files: dict[str, str] = Field(default_factory=dict)
    duration_ms: int = 0
    # v1 additive fields
    truncated: bool = False  # True if any captured output hit max_output_bytes
    execution_mode: Literal["docker", "mock"] = "docker"  # stamped by the executor
    undecoded_sha256: Optional[dict[str, str]] = Field(
        default=None,
        description='SHA-256 of the raw captured bytes of every output that is not valid UTF-8, keyed '
                    '"stdout", "stderr" or "file:<name>". The text fields only approximate those outputs. '
                    '{} means all captured output is valid UTF-8; null means it was not recorded.')
    image_id: Optional[str] = Field(
        default=None,
        description='Immutable ID (sha256:...) of the image the program was run in. null: not recorded.')
    runtime_version: Optional[str] = Field(
        default=None,
        description='Compiler (COBOL) or interpreter (Python) version reported by that image itself, read '
                    'without any program present. null: not recorded.')
    attempts: Optional[int] = Field(
        default=None, ge=0,
        description='Containers tried for this result, counting a shared compile: 0 none, 1 first attempt, '
                    '2 retried after an infrastructure failure before the program started. null: not recorded.')


class CompileResult(BaseModel):
    status: Literal["ok", "compile_error", "timeout", "infra_error", "not_applicable"]
    stderr: str = ""
    duration_ms: int = 0


class ExecuteResponse(BaseModel):
    language: Language
    results: list[ExecResult]
    # v1 additive fields
    mode: Literal["isolated", "batch"] = "isolated"
    compile: Optional[CompileResult] = None  # batch mode only


# ---- Runs / verification persistence (results produced by Luzain's engine) ----

class RunStatus(str, Enum):
    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"


class RunCreate(BaseModel):
    name: str
    cobol_source: str
    python_source: Optional[str] = None
    business_rules: Optional[list[dict]] = None
    # v1 additive fields
    test_cases: Optional[list[TestCase]] = None
    unsupported_constructs: Optional[list[dict]] = None


class Progress(BaseModel):
    """Pipeline progress. `stage` is a label set by the pipeline; the API does not interpret it."""
    stage: str = Field(..., max_length=64)
    completed: Optional[int] = Field(default=None, ge=0)
    total: Optional[int] = Field(default=None, ge=0)
    message: str = Field(default="", max_length=500)
    updated_at: Optional[datetime] = None  # set by the server


class Run(RunCreate):
    id: int
    status: RunStatus
    created_at: datetime
    verification: Optional[dict] = None   # VerificationReport JSON (typed when schema_version == "1")
    mutation: Optional[dict] = None       # MutationReport JSON (typed when schema_version == "1")
    # v1 additive fields
    progress: Optional[Progress] = None
    evidence: Optional[dict] = None       # EvidenceReport JSON (typed when schema_version == "1")


class RunResultsUpdate(BaseModel):
    status: Optional[RunStatus] = None
    python_source: Optional[str] = None
    business_rules: Optional[list[dict]] = None
    verification: Optional[dict] = None
    mutation: Optional[dict] = None
    # v1 additive fields
    test_cases: Optional[list[TestCase]] = None
    unsupported_constructs: Optional[list[dict]] = None
    progress: Optional[Progress] = None
    evidence: Optional[dict] = None


class CandidateEdit(BaseModel):
    """Human edit of the Python candidate (the review UI's Edit action)."""
    python_source: str = Field(..., max_length=500_000)
    editor: str = Field(..., min_length=1, max_length=100)
    comment: str = ""


class ReviewDecision(str, Enum):
    approve = "approve"
    reject = "reject"
    needs_changes = "needs_changes"


class ReviewCreate(BaseModel):
    reviewer: str = Field(..., min_length=1, max_length=100)
    decision: ReviewDecision
    comment: str = ""
    target: Optional[str] = None  # e.g. "rule:R3", "test:TC12", "mutant:M7"


class Review(ReviewCreate):
    id: int
    run_id: int
    created_at: datetime
