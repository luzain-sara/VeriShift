// Request and response shapes of the existing backend: backend/app/schemas.py
// and backend/app/reports.py. Only the fields this extension uses are listed.

export type RunStatus = 'pending' | 'running' | 'completed' | 'failed';

export interface Progress {
    stage: string;
    completed?: number | null;
    total?: number | null;
    message?: string;
}

/** GET /api/runs/{id}/progress */
export interface RunProgress {
    status: RunStatus;
    progress?: Progress | null;
}

export interface TestCase {
    id: string;
    stdin?: string;
    output_files?: string[];
    [field: string]: unknown;
}

export interface BusinessRule {
    id?: string;
    description?: string;
    cobol_lines?: number[];
}

/** One entry of GET /api/runs, and the answer of GET /api/runs/{id}. */
export interface VerificationRun extends RunProgress {
    id: number;
    name: string;
    created_at: string;
    cobol_source: string;
    python_source?: string | null;
    /** Set when the run was made from a project snapshot. */
    project_id?: number | null;
    snapshot_id?: number | null;
    module_path?: string | null;
    test_cases?: TestCase[] | null;
    business_rules?: BusinessRule[] | null;
}

export type ExecutionMode = 'docker' | 'mock';

/** One program's execution of one test case. */
export interface ExecutionSide {
    status?: string;
    exit_code?: number | null;
    stderr: string;
    truncated?: boolean;
    output_files?: Record<string, string>;
    /** Outputs that are not valid UTF-8 (newer backends only). */
    undecoded_sha256?: Record<string, string> | null;
}

/** A rule read from the COBOL by the v2 backend; unreviewed. */
export interface ExtractedRule {
    id: string;
    kind: string;
    condition_text?: string | null;
    source_refs?: { path: string; start_line: number; end_line: number }[];
    lines?: number[];
}

export interface CaseComparison {
    test_case_id: string;
    origin: string;
    verdict: string;
    diffs: {
        channel: string;
        line?: number | null;
        expected: string;
        actual: string;
    }[];
    cobol: ExecutionSide;
    python: ExecutionSide;
}

export interface VerificationReport {
    schema_version: '1';
    execution_mode: ExecutionMode;
    total: number;
    matched: number;
    mismatched: number;
    errored: number;
    cases: CaseComparison[];
}

export interface MutationReport {
    schema_version: '1';
    execution_mode: ExecutionMode;
    total: number;
    killed: number;
    survived: number;
    timeout: number;
    invalid: number;
    suspected_equivalent: number;
    mutants: {
        id: string;
        line: number;
        description: string;
        status: string;
        rule_ids: string[];
    }[];
}

export interface EvidenceReport {
    schema_version: '1';
    verification?: VerificationReport | null;
    mutation?: MutationReport | null;
    generated_tests: {
        id: string;
        accepted: boolean;
        kills_target: boolean;
        reason: string;
    }[];
    unsupported_constructs: {
        construct: string;
        line?: number | null;
        note: string;
    }[];
    limitations: string[];
}

/**
 * GET /api/runs/{id}/evidence. The reports are `unknown` because the backend
 * also returns old reports without a schema_version, in any shape.
 */
export interface Execution {
    /** 'not_run' means no program ran, whatever sandbox was configured. */
    status: 'real_sandbox' | 'mock' | 'not_run';
    coverage: 'none' | 'partial' | 'complete';
    cases_total: number;
    cases_executed: number;
}

/** The backend's own judgement of the stored evidence (newer backends). */
export interface Trust {
    /** False when the evidence was not sealed by the server's pipeline. */
    server_generated: boolean;
    approval_eligible: boolean;
    approval_blockers: string[];
    /** Names the stored evidence; newer backends need it back to approve. */
    evidence_revision?: string | null;
}

/** Whether a person's approval counts as verified, decided by the backend. */
export interface Acceptance {
    verification_state: string;
    human_decision: string | null;
    verified_acceptance: boolean;
}

export interface EvidenceView {
    trust?: Trust;
    /** Only newer backends say this. */
    acceptance?: Acceptance | null;
    /** Only the v2 backend reports what was actually executed. */
    execution?: Execution;
    evidence: unknown;
    verification: unknown;
    mutation: unknown;
    stale: boolean;
    stale_reasons: string[];
}

export type ReviewDecision = 'approve' | 'reject' | 'needs_changes';

export interface Review {
    reviewer: string;
    decision: ReviewDecision;
    comment: string;
    target?: string | null;
    created_at: string;
}

/** GET /api/runs/{id}/test-proposals. Inputs worth adding, not executed. */
export interface TestProposals {
    execution_mode?: string | null;
    proposals: {
        test_case: Record<string, unknown>;
        rationale: string[];
    }[];
}

/** GET /api/runs/{id}/repair-proposals (only the fields used here). */
export interface RepairProposal {
    id: number;
    status: 'generating' | 'proposed' | 'failed' | 'stale' | 'applied' |
        'rejected' | 'cancelled';
    base_sha256: string;
    proposed_source?: string | null;
    proposed_sha256?: string | null;
    reason?: string | null;
    model?: string | null;
    error_code?: string | null;
}

export interface CandidateVersion {
    version: number;
    candidate_sha256: string;
    origin: string;
    created_at: string;
    python_source: string;
}

export interface CandidateVersions {
    current_version: number;
    current_candidate_sha256: string;
    versions: CandidateVersion[];
}
