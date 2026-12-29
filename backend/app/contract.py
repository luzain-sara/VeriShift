"""The published API contract: response shapes, error codes and authentication for OpenAPI.

This only describes. No route validates or filters its response through these models, so documenting
a route can never change what it returns. tests/test_v2_contract.py calls every route and fails when
a response has a field these models do not name, or a code the tables below do not list."""
from typing import Any, Literal, Optional, Union

import re

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel, Field
from pydantic.json_schema import models_json_schema

from .security import _EXPENSIVE
from .routers.projects import FileInfo, Snapshot
from .schemas import Progress, RunStatus
from .schemas_v2 import EvidenceTrust
from .schemas_v2 import Review, Run

DESCRIPTION = """VeriShift backend API. Integration guide: docs/v2/INTEGRATION_GUIDE.md.

**Access.** Without `VERISHIFT_API_TOKEN` only this machine is answered and no credential is needed.
With it, every route except `/api/health` and this documentation needs `Authorization: Bearer <token>`.

**Errors.** `{"detail": ...}`. v2 routes use `{"code", "message", ...}`; v1 run routes keep a string;
request-schema errors keep FastAPI's list.

**Execution mode.** Every execution result says `docker` (real) or `mock` (development double).
A `mock` result is never evidence about the COBOL."""


class ErrorDetail(BaseModel):
    code: str
    message: str


class ApiError(BaseModel):
    detail: Union[ErrorDetail, str, list[dict]]


# ---------- shared pieces ----------

class SourceRef(BaseModel):
    path: str
    start_line: int
    end_line: int


class SourceSegment(BaseModel):
    start: int
    end: int
    path: str
    path_start: int
    path_end: int


class Issue(BaseModel):
    code: str
    path: str
    line: int
    name: str
    message: str
    blocking: bool


class Edge(BaseModel):
    kind: Literal["copy", "call"]
    from_: str = Field(..., alias="from")
    line: int
    name: str
    status: str
    to: list[str] = Field(..., description="at most 10 candidates")


# ---------- v1 routes that had no documented shape ----------

class DockerStatus(BaseModel):
    available: bool
    detail: str


class TranslationStatus(BaseModel):
    available: bool
    model: Optional[str] = None


class Health(BaseModel):
    status: str
    docker: DockerStatus
    translation: TranslationStatus


class ProgressResponse(BaseModel):
    run_id: int
    status: RunStatus
    progress: Optional[Progress]


class CandidateResponse(BaseModel):
    run: Run
    reverification: Literal["queued", "no_pipeline_registered"]


class ReverifyResponse(BaseModel):
    run_id: int
    candidate_sha256: str
    reverification: Literal["queued"]


class TranslateResponse(BaseModel):
    run_id: int
    translation: Literal["queued"]


class EvidenceView(BaseModel):
    run_id: int
    status: RunStatus
    candidate_sha256: Optional[str]
    evidence: Optional[dict]
    verification: Optional[dict]
    mutation: Optional[dict]
    execution_modes: list[str] = Field(..., description="Configured sandbox stamped on the stored reports "
                                       "('docker' and/or 'mock'). Not evidence that anything ran: use execution.")
    execution: "ExecutionSummary"
    trust: EvidenceTrust
    stale: bool
    stale_reasons: list[str]
    acceptance: Optional["Acceptance"] = None  # absent in files saved by earlier versions


class Acceptance(BaseModel):
    verification_state: str = Field(..., description="unverified, unavailable, mock, unattested, failed, "
                                    "inconclusive or verified")
    human_decision: Optional[str] = Field(..., description="The current review decision, if any")
    verified_acceptance: bool = Field(..., description="True only for a current approve of verified evidence. "
                                      "The server refuses to approve evidence that is not verified.")


# ---------- projects ----------

class Origin(BaseModel):
    repository: str
    ref: str
    commit_sha: str
    subdirectory: str
    skipped_count: int
    created_at: str


class InventoryFile(BaseModel):
    path: str
    kind: Literal["program", "copybook"]
    source_format: str
    program_ids: list[str]
    entry_point: bool


class SnapshotFile(InventoryFile):
    sha256: str
    size_bytes: int


class FilesResponse(BaseModel):
    project_id: int
    snapshot: Snapshot
    origins: list[Origin]
    files: list[SnapshotFile]


class ModuleSupport(BaseModel):
    path: str
    supported: bool
    issues: list[Issue]
    used_files: list[str]
    source_map: Optional[list[SourceSegment]]
    explanation: str


class Dependencies(BaseModel):
    project_id: int
    snapshot_id: int
    files: list[InventoryFile]
    edges: list[Edge] = Field(..., description="at most 5000; edges_total is the full count")
    edges_total: int
    issues: list[Issue] = Field(..., description="at most 500, blocking first")
    issues_total: int
    module: Optional[ModuleSupport]


class GraphNode(BaseModel):
    path: str
    kind: Literal["program", "copybook"]
    program_ids: list[str]
    entry_point: bool


class MigrationProgram(BaseModel):
    path: str
    supported: bool
    reasons: list[str]
    calls: list[str]
    copybooks: list[str]
    blocked_dependencies: list[str]


class MigrationStep(BaseModel):
    step: int
    cycle: bool
    programs: list[MigrationProgram]


class Graph(BaseModel):
    project_id: int
    snapshot_id: int
    nodes: list[GraphNode]
    edges: list[Edge]
    edges_total: int
    call_cycles: list[list[str]]
    copy_cycles: list[list[str]]
    migration_order: list[MigrationStep]
    unresolved: list[Issue]
    unresolved_total: int
    programs_not_analyzed: int
    order_complete: bool


# ---------- rules ----------

class Side(BaseModel):
    records_checked: int
    violating_cases: list[str]
    unsupported_cases: list[str]


class Evaluation(BaseModel):
    reference: Side
    candidate: Side


class ContractEntry(BaseModel):
    contract: dict
    provenance: Literal["derived_from_source", "human_reviewed"]
    basis: Any = None
    reviewer: Optional[str] = None
    created_at: Optional[str] = None
    verification_status: Optional[str] = None
    evaluation: Optional[Evaluation] = None


class ExtractedRule(BaseModel):
    id: str
    kind: str
    paragraph: Optional[str]
    extraction: str
    proven: bool
    condition: Optional[dict]
    condition_text: Optional[str]
    guards: list
    actions: list
    otherwise: list
    variables: list[str]
    lines: list[int]
    semantics: Literal["supported", "ambiguous"]
    reasons: list[str]
    contracts: list[ContractEntry]
    reached_via: list[dict]
    source_refs: list[SourceRef]


class DataItem(BaseModel):
    name: str
    level: int
    line: int
    picture: Optional[str]
    category: Optional[str]
    signed: bool
    integer_digits: Optional[int]
    decimal_digits: Optional[int]
    condition_values: list
    parent: Optional[str]


class UnsupportedLine(BaseModel):
    line: int
    construct_: str = Field(..., alias="construct")


class Extraction(BaseModel):
    extractor: str
    rules: list[ExtractedRule]
    data_items: list[DataItem]
    limitations: list[str]
    unsupported: list[UnsupportedLine]


class ProjectRules(Extraction):
    project_id: int
    snapshot_id: int
    module_path: str
    complete: bool
    dependency_issues: list[Issue]


class RunSourceExtraction(Extraction):
    cobol_sha256: str
    execution_mode: Optional[str]


class RunExtraction(RunSourceExtraction):
    run_id: int


class ReviewedContract(BaseModel):
    contract: dict
    provenance: Literal["human_reviewed"]
    reviewer: str
    created_at: str


class RunRule(BaseModel):
    rule_id: Optional[str]
    description: Any
    condition: Any
    expected_behavior: Any
    cobol_lines: Optional[list[int]]
    reference_status: str
    source_refs: list[SourceRef]
    snapshot_id: Optional[int]
    cobol_sha256: str
    extraction: str
    uncertainties: Any
    contract: Optional[ReviewedContract]
    verification_status: str
    evaluation: Optional[Evaluation]
    execution_mode: Optional[str]


class RunRules(BaseModel):
    run_id: int
    rules: list[RunRule]


class ProposedContract(BaseModel):
    rule_id: str
    contract: dict


class RejectedContract(BaseModel):
    rule_id: str
    reason: str


class ContractProposals(BaseModel):
    run_id: int
    provenance: Literal["model_proposed"]
    trusted: Literal[False]
    proposals: list[ProposedContract]
    rejected: list[RejectedContract]


class TestProposal(BaseModel):
    test_case: dict = Field(..., description="a TestCase, ready to add to the run's test_cases")
    rationale: list[str]
    target_mutant_ids: list[str]
    expected: Optional[dict[str, str]]
    expected_source: Literal["reviewed_contract", "original_cobol_execution_required"]
    status: Literal["not_run"]


class TestProposals(BaseModel):
    run_id: int
    evidence_current: bool
    execution_mode: Optional[str]
    proposals: list[TestProposal]
    surviving_mutants_without_reviewed_contract: list[str]


# ---------- candidate versions, repair, export ----------

class VersionInfo(BaseModel):
    version: int
    candidate_sha256: str
    origin: str
    created_at: str


class Version(VersionInfo):
    python_source: str


class VersionList(BaseModel):
    run_id: int
    current_version: Optional[int]
    current_candidate_sha256: Optional[str]
    versions: list[Version]


class VersionRestored(BaseModel):
    run_id: int
    candidate_version: int
    candidate_sha256: str
    reverification: Literal["queued", "no_pipeline_registered"]


class VerificationAfter(BaseModel):
    status: Literal["pending", "executed", "incomplete", "not_executed", "superseded"]
    execution_mode: Optional[str] = None
    total: Optional[int] = None
    matched: Optional[int] = None
    mismatched: Optional[int] = None
    errored: Optional[int] = None


class RepairProposal(BaseModel):
    id: int
    run_id: int
    snapshot_id: Optional[int]
    base_version: Optional[int]
    base_sha256: str
    suite_sha256: str
    attempt: int
    status: Literal["generating", "proposed", "applied", "rejected", "stale", "failed", "cancelled"]
    proposed_source: Optional[str]
    proposed_sha256: Optional[str]
    reason: str
    uncertainties: list[str]
    mismatched_before: int
    context: Optional[dict]
    execution_mode_before: Optional[str]
    error_code: Optional[str]
    model: Optional[str]
    created_at: str
    decided_by: Optional[str]
    decided_at: Optional[str]
    diff: Optional[str]
    verification_after: Optional[VerificationAfter]


class RepairApplied(BaseModel):
    proposal: RepairProposal
    reverification: Literal["queued", "no_pipeline_registered"]


class RepairSummary(BaseModel):
    id: int
    attempt: int
    status: str
    base_version: Optional[int]
    base_sha256: str
    proposed_sha256: Optional[str]
    reason: str
    error_code: Optional[str]
    model: Optional[str]
    created_at: str
    decided_by: Optional[str]
    decided_at: Optional[str]


class ProvenanceProject(BaseModel):
    project_id: int
    snapshot_id: int
    snapshot_digest: str
    module_path: str
    files: list[FileInfo]
    origins: list[Origin]
    used_files: list[str]
    dependency_notes: list[Issue]
    source_map: Optional[list[SourceSegment]]


class FailingCase(BaseModel):
    test_case_id: str
    verdict: str


class ExecutionCounts(BaseModel):
    total: int
    matched: int
    mismatched: int
    errored: int


class ExecutionSummary(BaseModel):
    """Observed execution of the current candidate."""
    status: Literal["not_run", "mock", "real_sandbox"] = Field(
        ..., description="not_run when no program ran, whatever sandbox was configured, or when the "
                         "evidence is not this server's own (see trust)")
    configured_mode: Optional[Literal["docker", "mock"]]
    coverage: Literal["none", "partial", "complete"]
    cases_total: int
    cases_executed: int = Field(..., description="Cases where both the COBOL and the Python program ran")
    verification: Optional[ExecutionCounts]
    failing_cases: list[FailingCase]


class GeminiInfo(BaseModel):
    repair_models: list[str]
    token_usage: None = Field(..., description="not recorded")
    note: str


class Provenance(BaseModel):
    cobol_sha256: str
    candidate_sha256: Optional[str]
    candidate_version: Optional[int]
    suite_sha256: str
    project: Optional[ProvenanceProject]
    candidate_versions: list[VersionInfo]
    rules: list[RunRule]
    extraction: RunSourceExtraction
    execution: ExecutionSummary
    unsupported_constructs: list
    limitations: list[str]
    repair_proposals: list[RepairSummary]
    gemini: GeminiInfo


class Export(BaseModel):
    export_schema_version: str
    exported_at: str
    notice: Optional[str]
    run: Run
    evidence_view: EvidenceView
    reviews: list[Review]
    latest_human_decision: Optional[str]
    provenance: Provenance
    ai_usage: list[dict]


# ---------- checkpoints ----------

class CheckpointInfo(BaseModel):
    id: int
    project_id: int
    name: str
    created_by: str
    created_at: str


class CheckpointEntry(BaseModel):
    run_id: int
    module_path: str
    snapshot_id: Optional[int]
    candidate_version: Optional[int]
    candidate_sha256: Optional[str]
    suite_sha256: str
    status: RunStatus
    execution_mode: Optional[str]
    decision: Optional[str]
    current_candidate_sha256: Optional[str]
    differs: bool
    suite_changed: bool
    suite_restorable: bool


class Checkpoint(CheckpointInfo):
    entries: list[CheckpointEntry]
    runs_created_since: list[int]


class SkippedRun(BaseModel):
    run_id: int
    reason: str


class CheckpointRestored(BaseModel):
    checkpoint_id: int
    restored: list[int]
    unchanged: list[int]
    skipped: list[SkippedRun]
    suites_restored: list[int]
    suites_unavailable: list[int]
    suite_changed: list[int]
    runs_created_since: list[int]
    reverification: dict[str, str]


# ---------- usage and cancellation ----------

class AiCall(BaseModel):
    id: int
    run_id: int
    candidate_sha256: Optional[str]
    operation: str
    requested_model: str
    model: Optional[str]
    duration_ms: int
    input_tokens: Optional[int]
    output_tokens: Optional[int]
    total_tokens: Optional[int]
    retries: int
    outcome: str
    estimated_cost_usd: Optional[float]
    created_at: str


class AiUsage(BaseModel):
    run_id: int
    calls: list[AiCall]


class RunCancel(BaseModel):
    run_id: int
    state: Literal["cancelled", "cancel_requested"]


# ---------- mainframe ----------

class MainframeStatus(BaseModel):
    configured: bool
    host: Optional[str]
    allowed_datasets: list[str]
    problem: Optional[str]


class MainframeTest(BaseModel):
    ok: bool
    host: str
    datasets_visible: int
    truncated: bool


class DatasetMetadata(BaseModel):
    name: str
    dsorg: Optional[str]
    recfm: Optional[str]
    lrecl: Optional[int]
    organization: Literal["partitioned", "sequential", "unsupported", "unknown"]


class DatasetList(BaseModel):
    datasets: list[str]
    truncated: bool = Field(..., description="true: z/OSMF may have more than are listed")
    details: list[DatasetMetadata]


class DatasetContent(BaseModel):
    dataset: str
    member: Optional[str]
    dsorg: Optional[str]
    recfm: Optional[str]
    lrecl: Optional[int]
    mode: Literal["record", "binary", "text"]
    content_encoding: Literal["base64", "utf-8"]
    content: str
    byte_length: int
    sha256: str
    record_lengths: Optional[list[int]]
    framed_sha256: Optional[str]
    source_encoding: Optional[str]
    encoding_provenance: Literal["declared", "assumed", "unknown"]
    lossless: bool
    source: str


class DataArtifact(BaseModel):
    id: int
    path: str
    dataset: str
    member: Optional[str]
    dsorg: Optional[str]
    recfm: Optional[str]
    lrecl: Optional[int]
    mode: Literal["record", "binary"]
    byte_length: int
    sha256: str
    framed_sha256: Optional[str]
    source_encoding: Optional[str]
    encoding_provenance: Literal["declared", "unknown"]
    source: str
    created_at: str
    execution_supported: bool
    execution_note: str


class DataArtifactContent(DataArtifact):
    content_encoding: Literal["base64"]
    content: str
    record_lengths: Optional[list[int]]


class MemberList(BaseModel):
    dataset: str
    members: list[str]
    truncated: bool


class MemberContent(BaseModel):
    dataset: str
    member: str
    content: str


class UssFileContent(BaseModel):
    path: str
    content: str


AI_USAGE_HEADER = {
    "description": "recorded: no AI usage is known to be missing. pending: some still waits to be stored. "
                   "unavailable: some could not be kept. Missing usage does not mean zero tokens or cost.",
    "schema": {"type": "string", "enum": ["recorded", "pending", "unavailable"]}}


# ---------- which route returns what ----------

# Success bodies of routes that declare no response model. A tuple means "one of"; [X] a list of X.
# ---------- deployment, remote runs and jobs ----------

class Capabilities(BaseModel):
    provider: Optional[str]
    environment: Optional[str] = Field(..., description="the operator's label; 'stand-in' is not a mainframe")
    deploy: bool
    run_python: bool
    uss_root: Optional[str]
    jcl_members: list[str]
    problem: Optional[str]


class UssEntry(BaseModel):
    name: str
    type: str
    size: int


class UssListing(BaseModel):
    path: str
    entries: list[UssEntry]
    truncated: bool


class DeployedFile(BaseModel):
    name: str
    sha256: str
    size: int


class Integrity(BaseModel):
    result: Literal["match", "mismatch"]
    checked_at: str


class Deployment(BaseModel):
    id: int
    run_id: int
    snapshot_id: Optional[int]
    status: Literal["planned", "deploying", "deployed", "integrity_failed", "failed"]
    cobol_sha256: str
    candidate_sha256: str
    suite_sha256: str
    evidence_sha256: str
    host: str
    environment: str
    directory: Optional[str]
    files: list[DeployedFile]
    integrity: Optional[Integrity]
    requested_by: str
    approved_by: Optional[str]
    error_code: Optional[str]
    created_at: str
    decided_at: Optional[str]
    current: bool = Field(..., description="false: the run's candidate, suite or evidence changed since")


class SpoolFile(BaseModel):
    stepname: str
    ddname: str
    content: str
    truncated: bool


class ParityDiff(BaseModel):
    channel: str
    line: Optional[int]
    expected: Optional[str]
    actual: Optional[str]


class Parity(BaseModel):
    verdict: Literal["match", "mismatch", "error"]
    channels: list[str]
    diffs: list[ParityDiff]
    diff_count: int


class Job(BaseModel):
    id: int
    kind: Literal["python", "jcl_member"]
    deployment_id: Optional[int]
    test_case_id: Optional[str]
    member: Optional[str]
    environment: str
    jobname: Optional[str]
    jobid: Optional[str]
    status: Literal["submitting", "submitted", "active", "finished", "failed"]
    retcode: Optional[str]
    spool: list[SpoolFile]
    parity: Optional[Parity]
    requested_by: str
    error_code: Optional[str]
    created_at: str
    finished_at: Optional[str]


# graph, plan, candidate, steps and execution are the models of pipeline/workflow_contracts.py
# (docs/v2/WORKFLOW_CONTRACT.md); they are not repeated here.
class WorkflowAnalysis(BaseModel):
    project_id: int
    snapshot_id: int
    supported: bool
    problems: list[str]
    graph: Optional[dict[str, Any]]
    plan: Optional[dict[str, Any]]
    input_datasets: list[str]
    default_datasets: list[str]
    issues: list[dict[str, str]]
    programs: list[str]


class WorkflowRunQueued(BaseModel):
    id: int
    status: str
    candidate_sha256: str
    ignored: list[str]


class WorkflowModernizationQueued(BaseModel):
    id: int
    candidate_run_id: int
    status: str
    stage: str
    snapshot_id: int
    duplicate: bool


class WorkflowRunSummary(BaseModel):
    id: int
    snapshot_id: int
    side: Literal["cobol", "python"]
    status: Literal["queued", "running", "completed", "failed", "incomplete"]
    lane: Literal["original", "modernized"]
    stage: Optional[Literal["queued", "translating", "executing", "finished"]]
    origin: Optional[Literal["original", "submitted", "generated"]]
    parent_run_id: Optional[int]
    error_code: Optional[str]
    candidate_sha256: Optional[str]
    has_candidate: bool = False
    plan_sha256: str
    scenario_sha256: str
    created_at: str
    finished_at: Optional[str]


class WorkflowProgress(BaseModel):
    done: int
    total: int


class WorkflowRun(WorkflowRunSummary):
    project_id: int
    candidate: dict[str, Any]
    scenario: dict[str, Any]
    steps: list[dict[str, Any]]
    execution: Optional[dict[str, Any]]
    progress: WorkflowProgress
    problems: Optional[list[str]]
    ai_calls: Optional[list[dict[str, Any]]]
    environment: str
    modules: dict[str, str]
    datasets: dict[str, dict[str, str]]


class WorkflowStepOutcome(BaseModel):
    status: str
    return_code: Optional[int]


class WorkflowStepParity(BaseModel):
    step_id: str
    verdict: Literal["match", "mismatch", "inconclusive"]
    differing: list[str]
    role: Optional[Literal["first_divergence", "root_cause_candidate", "propagated"]]
    reference: WorkflowStepOutcome
    candidate: WorkflowStepOutcome


class WorkflowParity(BaseModel):
    run_id: int
    reference_run_id: int
    project_id: int
    snapshot_id: int
    scenario_id: str
    scenario_sha256: str
    plan_sha256: str
    candidate_sha256: str
    reference_candidate_sha256: str
    execution_mode: Literal["docker", "mock"]
    verdict: Literal["match", "mismatch", "inconclusive"]
    order_preserved: Optional[bool]
    first_divergence: Optional[str]
    steps: list[WorkflowStepParity]
    final_datasets: dict[str, Literal["match", "mismatch", "inconclusive"]]


class WorkflowRepairQueued(BaseModel):
    id: int
    parent_run_id: int
    reference_run_id: int
    status: str
    step_id: str
    program: str
    reason: str
    previous_candidate_sha256: str
    candidate_sha256: str
    evidence: dict[str, Any]
    ai_calls: list[dict[str, Any]]


class WorkflowJudgement(BaseModel):
    run_id: int
    parent_run_id: int
    candidate_sha256: str
    parent_candidate_sha256: str
    suite_sha256: str
    changed_programs: list[str]
    target_steps: list[str]
    decision: Literal["rejected", "awaiting_review", "incomplete"]
    regressions: list[str]
    target_still_differs: list[str]
    all_scenarios_match: bool
    unresolved: list[dict[str, Any]]
    scenarios: list[dict[str, Any]]
    missing: list[dict[str, str]]
    execution_mode: Optional[Literal["docker", "mock"]]
    review_eligible: bool
    approval_supported: bool
    human_decision: Optional[str]


class WorkflowReviewRecord(BaseModel):
    id: int
    project_id: int
    run_id: int
    snapshot_id: int
    candidate_sha256: str
    reviewer: str
    decision: Literal["approve", "reject", "edit"]
    comment: str
    evidence_revision: str
    evidence: list[dict[str, Any]]
    created_at: str


class WorkflowReviewState(BaseModel):
    run_id: int
    project_id: int
    snapshot_id: int
    candidate_sha256: str
    eligible: bool
    blockers: list[dict[str, str]]  # code, and where it applies scenario_id, input_sha256 or run_id
    required_scenarios: list[dict[str, Any]]
    evidence_revision: str
    human_decision: Optional[Literal["approve", "reject"]]
    reviews: list[WorkflowReviewRecord]


class WorkflowEditQueued(BaseModel):
    id: int
    parent_run_id: int
    status: str
    changed_programs: list[str]
    previous_candidate_sha256: str
    candidate_sha256: str


_DEPLOYMENT = "/api/deployments/{deployment_id}"
_JOB = "/api/mainframe/jobs/{job_id}"

RESPONSES: dict[tuple[str, str], Any] = {
    ("get", "/api/projects/{project_id}/workflow"): WorkflowAnalysis,
    ("post", "/api/projects/{project_id}/workflow-modernizations"): WorkflowModernizationQueued,
    ("post", "/api/workflow-runs"): WorkflowRunQueued,
    ("get", "/api/workflow-runs/{run_id}"): WorkflowRun,
    ("get", "/api/projects/{project_id}/workflow-runs"): [WorkflowRunSummary],
    ("get", "/api/workflow-runs/{run_id}/parity"): WorkflowParity,
    ("post", "/api/workflow-runs/{run_id}/repair"): WorkflowRepairQueued,
    ("get", "/api/workflow-runs/{run_id}/judgement"): WorkflowJudgement,
    ("get", "/api/workflow-runs/{run_id}/review"): WorkflowReviewState,
    ("post", "/api/workflow-runs/{run_id}/reviews"): WorkflowReviewRecord,
    ("post", "/api/workflow-runs/{run_id}/edit"): WorkflowEditQueued,
    ("get", "/api/mainframe/capabilities"): Capabilities,
    ("get", "/api/mainframe/uss"): UssListing,
    ("get", "/api/mainframe/uss/file"): UssFileContent,
    ("get", "/api/mainframe/datasets/{dataset}/members/{member}"): MemberContent,
    ("post", "/api/runs/{run_id}/deployments"): Deployment,
    ("get", "/api/runs/{run_id}/deployments"): [Deployment],
    ("get", _DEPLOYMENT): Deployment,
    ("post", _DEPLOYMENT + "/approve"): Deployment,
    ("post", _DEPLOYMENT + "/verify"): Deployment,
    ("post", _DEPLOYMENT + "/executions"): Job,
    ("post", "/api/mainframe/jobs"): Job,
    ("get", "/api/mainframe/jobs"): [Job],
    ("get", _JOB): Job,
    ("post", _JOB + "/refresh"): Job,
    ("get", "/api/health"): Health,
    ("get", "/api/runs/{run_id}/progress"): ProgressResponse,
    ("get", "/api/runs/{run_id}/evidence"): EvidenceView,
    ("get", "/api/runs/{run_id}/export"): Export,
    ("post", "/api/runs/{run_id}/candidate"): CandidateResponse,
    ("post", "/api/runs/{run_id}/reverify"): ReverifyResponse,
    ("post", "/api/runs/{run_id}/translate"): TranslateResponse,
    ("get", "/api/runs/{run_id}/versions"): VersionList,
    ("get", "/api/runs/{run_id}/ai-usage"): AiUsage,
    ("post", "/api/runs/{run_id}/cancel"): RunCancel,
    ("post", "/api/runs/{run_id}/versions/{version}/restore"): VersionRestored,
    ("get", "/api/runs/{run_id}/rules"): RunRules,
    ("get", "/api/runs/{run_id}/extracted-rules"): RunExtraction,
    ("post", "/api/runs/{run_id}/rules/{rule_id}/contract"): (RunRule, ExtractedRule),
    ("post", "/api/runs/{run_id}/contract-proposals"): ContractProposals,
    ("get", "/api/runs/{run_id}/test-proposals"): TestProposals,
    ("get", "/api/runs/{run_id}/repair-proposals"): [RepairProposal],
    ("post", "/api/runs/{run_id}/repair-proposals"): RepairProposal,
    ("post", "/api/runs/{run_id}/repair-proposals/{proposal_id}/apply"): RepairApplied,
    ("post", "/api/runs/{run_id}/repair-proposals/{proposal_id}/reject"): RepairProposal,
    ("post", "/api/runs/{run_id}/repair-proposals/{proposal_id}/cancel"): RepairProposal,
    ("get", "/api/projects/{project_id}/files"): FilesResponse,
    ("get", "/api/projects/{project_id}/dependencies"): Dependencies,
    ("get", "/api/projects/{project_id}/graph"): Graph,
    ("get", "/api/projects/{project_id}/rules"): ProjectRules,
    ("post", "/api/projects/{project_id}/checkpoints"): Checkpoint,
    ("get", "/api/projects/{project_id}/checkpoints"): [CheckpointInfo],
    ("get", "/api/projects/{project_id}/checkpoints/{checkpoint_id}"): Checkpoint,
    ("post", "/api/projects/{project_id}/checkpoints/{checkpoint_id}/restore"): CheckpointRestored,
    ("get", "/api/mainframe/status"): MainframeStatus,
    ("post", "/api/mainframe/test"): MainframeTest,
    ("get", "/api/mainframe/datasets"): DatasetList,
    ("get", "/api/mainframe/datasets/{dataset}/content"): DatasetContent,
    ("get", "/api/mainframe/datasets/{dataset}/members/{member}/content"): DatasetContent,
    ("get", "/api/projects/{project_id}/data-artifacts"): [DataArtifact],
    ("get", "/api/projects/{project_id}/data-artifacts/{artifact_id}"): DataArtifactContent,
    ("get", "/api/mainframe/datasets/{dataset}/members"): MemberList,
}
# 202 is how a background repair answers
ALSO_ACCEPTED = {("post", "/api/runs/{run_id}/repair-proposals"): (202, RepairProposal)}

# v1 routes answer these with a string detail instead of a code.
STRING_ERRORS: dict[tuple[str, str], dict[int, str]] = {
    ("post", "/api/execute"): {422: "the request could exceed the server's time limit"},
    ("get", "/api/runs/{run_id}"): {404: "run not found"},
    ("patch", "/api/runs/{run_id}"): {404: "run not found", 422: "invalid report, or unstorable value",
                                      409: "invalid status transition, or the run is running"},
    ("post", "/api/runs/{run_id}/candidate"): {404: "run not found",
                                               409: "the run is running, or 'stale: ...' candidate"},
    ("get", "/api/runs/{run_id}/progress"): {404: "run not found"},
    ("get", "/api/runs/{run_id}/evidence"): {404: "run not found"},
    ("get", "/api/runs/{run_id}/export"): {404: "run not found"},
    ("post", "/api/runs/{run_id}/reviews"): {404: "run not found",
                                             409: "'stale: ...' candidate or evidence, or 'cannot approve: ...'",
                                             422: "approve without expected_candidate_sha256 or "
                                                  "expected_evidence_revision, or invalid input"},
    ("get", "/api/runs/{run_id}/reviews"): {404: "run not found"},
}

_PROJECT = ["project_not_found"]
_SNAPSHOT = ["project_not_found", "snapshot_not_found"]
_FILE = [*_SNAPSHOT, "file_not_found"]
_MAINFRAME = {502: ["mainframe_auth_failed", "mainframe_tls_failed", "mainframe_unreachable", "mainframe_error",
                    "mainframe_response_too_large"], 503: ["mainframe_not_configured"], 504: ["mainframe_timeout"]}
_RUN = ["run_not_found"]
# what the mainframe can refuse on the USS and job routes, besides _MAINFRAME
_REMOTE = {403: ["path_not_allowed", "jcl_not_allowed"], 404: ["mainframe_not_found"], 422: ["invalid_dataset"]}
_OPEN = [*_RUN, "proposal_not_found"]
_CONTENT = {**_MAINFRAME, 403: ["dataset_not_allowed"], 404: ["mainframe_not_found"],
            422: ["invalid_dataset", "invalid_member", "invalid_request", "not_text",
                  "unsupported_dataset_organization", "unsupported_record_format"]}

# v2 routes: {"detail": {"code": ...}}.
CODES: dict[tuple[str, str], dict[int, list[str]]] = {
    ("get", "/api/projects/{project_id}/workflow"): {404: _SNAPSHOT},
    ("post", "/api/workflow-runs"): {
        404: [*_SNAPSHOT, "candidate_not_found"],
        413: ["inputs_too_large", "candidate_too_large"],
        422: ["unsupported_workflow", "invalid_candidate", "invalid_inputs",
              "conflicting_fields", "invalid_request"],
        409: ["candidate_not_ready"],
        429: ["workflow_queue_full"]},
    ("post", "/api/projects/{project_id}/workflow-modernizations"): {
        404: _SNAPSHOT, 413: ["inputs_too_large"],
        422: ["unsupported_workflow", "invalid_inputs", "conflicting_fields"],
        429: ["workflow_queue_full"], 503: ["gemini_unavailable"]},
    ("get", "/api/workflow-runs/{run_id}"): {404: ["workflow_run_not_found"]},
    ("get", "/api/projects/{project_id}/workflow-runs"): {404: _PROJECT},
    ("get", "/api/workflow-runs/{run_id}/parity"): {
        404: ["workflow_run_not_found"], 409: ["run_not_ready", "candidate_not_ready", "incompatible_runs"],
        422: ["invalid_reference"]},
    ("post", "/api/workflow-runs/{run_id}/repair"): {
        404: ["workflow_run_not_found"],
        409: ["run_not_ready", "candidate_not_ready", "incompatible_runs", "stale_candidate", "not_repairable",
              "repair_in_progress", "attempts_exhausted"],
        422: ["invalid_reference", "budget_exceeded"], 429: ["workflow_queue_full"],
        502: ["gemini_failed", "invalid_proposal", "repair_failed"], 503: ["gemini_unavailable"]},
    ("get", "/api/workflow-runs/{run_id}/review"): {
        404: ["workflow_run_not_found"], 409: ["candidate_not_ready", "incompatible_runs"]},
    ("post", "/api/workflow-runs/{run_id}/reviews"): {
        404: ["workflow_run_not_found"],
        409: ["candidate_not_ready", "incompatible_runs", "stale_candidate", "stale_evidence", "not_eligible"],
        422: ["evidence_revision_required"]},
    ("post", "/api/workflow-runs/{run_id}/edit"): {
        404: ["workflow_run_not_found"], 409: ["candidate_not_ready", "stale_candidate", "no_change"],
        413: ["candidate_too_large"], 422: ["invalid_candidate"], 429: ["workflow_queue_full"]},
    ("get", "/api/workflow-runs/{run_id}/judgement"): {
        404: ["workflow_run_not_found"],
        409: ["run_not_ready", "candidate_not_ready", "incompatible_runs", "no_parent_candidate",
              "no_repair_target"],
        422: ["invalid_reference"]},
    ("post", "/api/runs"): {404: _FILE, 422: ["unsupported_dependency"]},
    ("get", "/api/projects/{project_id}"): {404: _PROJECT},
    ("post", "/api/projects/{project_id}/import"): {404: _PROJECT, 422: ["invalid_import"]},
    ("post", "/api/projects/{project_id}/import-git"): {
        404: [*_PROJECT, "repository_not_found"], 413: ["repository_too_large"],
        422: ["invalid_repository", "invalid_ref", "invalid_import"], 429: ["import_busy"],
        502: ["fetch_failed", "invalid_archive", "commit_mismatch"], 504: ["fetch_timeout"]},
    ("post", "/api/projects/{project_id}/import-zosmf"): {
        **_MAINFRAME, 403: ["dataset_not_allowed"], 404: [*_PROJECT, "mainframe_not_found"],
        422: ["invalid_import", "invalid_dataset", "invalid_member", "invalid_request",
              "unsupported_dataset_organization", "unsupported_record_format"]},
    ("get", "/api/mainframe/datasets/{dataset}/content"): _CONTENT,
    ("get", "/api/mainframe/datasets/{dataset}/members/{member}/content"): _CONTENT,
    ("get", "/api/projects/{project_id}/data-artifacts"): {404: _PROJECT},
    ("get", "/api/projects/{project_id}/data-artifacts/{artifact_id}"): {404: [*_PROJECT, "artifact_not_found"]},
    ("get", "/api/projects/{project_id}/files"): {404: _SNAPSHOT},
    ("get", "/api/projects/{project_id}/files/content"): {404: _FILE},
    ("get", "/api/projects/{project_id}/dependencies"): {404: _FILE},
    ("get", "/api/projects/{project_id}/graph"): {404: _SNAPSHOT},
    ("get", "/api/projects/{project_id}/rules"): {404: _FILE},
    ("post", "/api/projects/{project_id}/checkpoints"): {404: _PROJECT, 409: ["no_runs"]},
    ("get", "/api/projects/{project_id}/checkpoints"): {404: _PROJECT},
    ("get", "/api/projects/{project_id}/checkpoints/{checkpoint_id}"): {404: [*_PROJECT, "checkpoint_not_found"]},
    ("post", "/api/projects/{project_id}/checkpoints/{checkpoint_id}/restore"): {
        404: [*_PROJECT, "checkpoint_not_found", "version_not_found"], 409: ["run_not_ready", "stale_candidate",
                                                                             "already_current"]},
    ("get", "/api/runs/{run_id}/versions"): {404: _RUN},
    ("get", "/api/runs/{run_id}/ai-usage"): {404: _RUN},
    ("post", "/api/runs/{run_id}/cancel"): {404: _RUN, 409: ["not_cancellable"]},
    ("post", "/api/runs/{run_id}/reverify"): {
        404: _RUN, 409: ["run_not_ready", "no_candidate", "stale_candidate", "no_tests", "repair_in_progress"],
        503: ["verification_unavailable"]},
    ("post", "/api/runs/{run_id}/translate"): {
        404: _RUN, 409: ["run_not_ready", "has_candidate", "no_tests"], 503: ["translation_unavailable"]},
    ("post", "/api/runs/{run_id}/versions/{version}/restore"): {
        404: [*_RUN, "version_not_found"], 409: ["run_not_ready", "stale_candidate", "already_current"]},
    ("get", "/api/runs/{run_id}/rules"): {404: _RUN},
    ("get", "/api/runs/{run_id}/extracted-rules"): {404: _RUN},
    ("post", "/api/runs/{run_id}/rules/{rule_id}/contract"): {404: [*_RUN, "rule_not_found"],
                                                              422: ["invalid_contract"]},
    ("post", "/api/runs/{run_id}/contract-proposals"): {
        404: _RUN, 409: ["no_rules"], 422: ["budget_exceeded"], 502: ["gemini_failed"], 503: ["gemini_unavailable"]},
    ("get", "/api/runs/{run_id}/test-proposals"): {404: _RUN},
    ("get", "/api/runs/{run_id}/repair-proposals"): {404: _RUN},
    ("post", "/api/runs/{run_id}/repair-proposals"): {
        404: _RUN, 409: ["run_not_ready", "stale_candidate", "stale_evidence", "no_mismatch", "repair_in_progress",
                         "attempts_exhausted", "repair_cancelled"], 422: ["budget_exceeded"],
        502: ["gemini_failed", "invalid_proposal", "repair_failed"], 503: ["gemini_unavailable"]},
    ("post", "/api/runs/{run_id}/repair-proposals/{proposal_id}/apply"): {
        404: _OPEN, 409: ["proposal_not_open", "run_not_ready", "stale_candidate", "stale_proposal"]},
    ("post", "/api/runs/{run_id}/repair-proposals/{proposal_id}/reject"): {404: _OPEN, 409: ["proposal_not_open"]},
    ("post", "/api/runs/{run_id}/repair-proposals/{proposal_id}/cancel"): {404: _OPEN, 409: ["proposal_not_open"]},
    ("get", "/api/mainframe/uss"): {**_MAINFRAME, **_REMOTE},
    ("get", "/api/mainframe/uss/file"): {**_MAINFRAME, **_REMOTE, 422: ["not_text"]},
    ("get", "/api/mainframe/datasets/{dataset}/members/{member}"): {
        **_MAINFRAME, 403: ["dataset_not_allowed"], 404: ["mainframe_not_found"],
        422: ["invalid_dataset", "invalid_member", "not_text"]},
    ("post", "/api/runs/{run_id}/deployments"): {
        **_MAINFRAME, 404: _RUN, 409: ["stale_candidate", "not_deployable"]},
    ("get", "/api/runs/{run_id}/deployments"): {404: _RUN},
    ("get", "/api/deployments/{deployment_id}"): {404: ["deployment_not_found"]},
    ("post", "/api/deployments/{deployment_id}/approve"): {
        **_MAINFRAME, 404: ["deployment_not_found", "mainframe_not_found"],
        409: ["deployment_not_planned", "stale_candidate", "not_deployable", "uss_folder_not_created"],
        502: [*_MAINFRAME[502], "integrity_failed"]},
    ("post", "/api/deployments/{deployment_id}/verify"): {
        **_MAINFRAME, 404: ["deployment_not_found", "mainframe_not_found"], 409: ["deployment_not_deployed"]},
    ("post", "/api/deployments/{deployment_id}/executions"): {
        **_MAINFRAME, 404: ["deployment_not_found", "test_case_not_found", "mainframe_not_found"],
        409: ["deployment_not_deployed", "not_deployable", "integrity_failed", "uss_folder_not_created"],
        422: ["unsupported_test_case", "uss_path_too_long"], 502: [*_MAINFRAME[502], "integrity_failed"]},
    ("post", "/api/mainframe/jobs"): {**_MAINFRAME, 403: ["jcl_not_allowed"], 404: ["mainframe_not_found"]},
    ("get", "/api/mainframe/jobs/{job_id}"): {404: ["job_not_found"]},
    ("post", "/api/mainframe/jobs/{job_id}/refresh"): {**_MAINFRAME, 404: ["job_not_found", "mainframe_not_found"]},
    ("post", "/api/mainframe/test"): _MAINFRAME,
    ("get", "/api/mainframe/datasets"): _MAINFRAME,
    ("get", "/api/mainframe/datasets/{dataset}/members"): {
        **_MAINFRAME, 403: ["dataset_not_allowed"], 404: ["mainframe_not_found"], 422: ["invalid_dataset"]},
}


def error_codes(method: str, path: str) -> dict[int, list[str]]:
    """Every coded error a route can answer, including the ones the request guard adds to all."""
    codes = {status: list(values) for status, values in CODES.get((method, path), {}).items()}

    def add(status: int, *values: str):
        codes.setdefault(status, []).extend(v for v in values if v not in codes[status])

    if path != "/api/health":
        add(401, "unauthorized")
        add(403, "forbidden_client", "forbidden_host")
        if method != "get":
            add(403, "forbidden_origin")
    if method in ("post", "patch"):
        add(413, "request_too_large")
        add(422, "invalid_body")
    if method == "post" and _EXPENSIVE.fullmatch(re.sub(r"\{[a-z_]+\}", "1", path)):
        add(429, "rate_limited")
    return codes


def _models(spec_of) -> list:
    if isinstance(spec_of, (tuple, list)):
        return list(spec_of)
    return [spec_of]


def _schema(spec_of) -> dict:
    ref = lambda model: {"$ref": f"#/components/schemas/{model.__name__}"}  # noqa: E731
    if isinstance(spec_of, list):
        return {"type": "array", "items": ref(spec_of[0])}
    if isinstance(spec_of, tuple):
        return {"anyOf": [ref(m) for m in spec_of]}
    return ref(spec_of)


def build(app: FastAPI) -> dict:
    spec = get_openapi(title=app.title, version=app.version, description=DESCRIPTION, routes=app.routes)
    components = spec.setdefault("components", {})
    schemas = components.setdefault("schemas", {})
    wanted = [m for value in RESPONSES.values() for m in _models(value)] + [ApiError]
    _, generated = models_json_schema([(m, "validation") for m in dict.fromkeys(wanted)],
                                      ref_template="#/components/schemas/{model}")
    for name, schema in generated.get("$defs", {}).items():
        schemas.setdefault(name, schema)  # models the routes already declare keep their definition

    def body(schema: dict) -> dict:
        return {"application/json": {"schema": schema}}

    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            key = (method, path)
            responses = operation["responses"]
            if key in RESPONSES:
                success = next(s for s in ("200", "201", "202") if s in responses)
                responses[success]["content"] = body(_schema(RESPONSES[key]))
            if key in ALSO_ACCEPTED:
                status, model = ALSO_ACCEPTED[key]
                responses[str(status)] = {"description": "Accepted; poll until the status changes",
                                          "content": body(_schema(model))}
            strings = STRING_ERRORS.get(key, {})
            codes = error_codes(method, path)
            for status in sorted(set(codes) | set(strings)):
                parts = []
                if status in codes:
                    parts.append("code: " + ", ".join(codes[status]))
                if status in strings:
                    parts.append("string detail: " + strings[status])
                schema = _schema(ApiError)
                existing = responses.get(str(status), {}).get("content", {}).get("application/json", {}).get("schema")
                if existing:  # FastAPI's request-validation list
                    schema = {"anyOf": [existing, schema]}
                responses[str(status)] = {"description": "; ".join(parts), "content": body(schema)}
            if path == "/api/health":
                operation["security"] = []
            if method == "get" and path in ("/api/runs/{run_id}/ai-usage", "/api/runs/{run_id}/export"):
                responses["200"]["headers"] = {"X-AI-Usage-Status": AI_USAGE_HEADER}

    components["securitySchemes"] = {"bearerAuth": {
        "type": "http", "scheme": "bearer",
        "description": "Only when the server sets VERISHIFT_API_TOKEN."}}
    spec["security"] = [{}, {"bearerAuth": []}]
    return spec


def install(app: FastAPI) -> None:
    def openapi() -> dict:
        if app.openapi_schema is None:
            app.openapi_schema = build(app)
        return app.openapi_schema

    app.openapi = openapi
