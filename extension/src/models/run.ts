// Response shapes of the existing backend: backend/app/schemas.py and
// backend/app/reports.py. Only the fields this extension reads are listed.

export type RunStatus = 'pending' | 'running' | 'completed' | 'failed';

export interface Progress {
    stage: string;
    completed?: number | null;
    total?: number | null;
    message?: string;
}

/** One entry of GET /api/runs, and the answer of GET /api/runs/{id}. */
export interface VerificationRun {
    id: number;
    name: string;
    status: RunStatus;
    created_at: string;
    cobol_source: string;
    python_source?: string | null;
    test_cases?: { id: string }[] | null;
    progress?: Progress | null;
}

export type ExecutionMode = 'docker' | 'mock';

export interface VerificationReport {
    schema_version: '1';
    execution_mode: ExecutionMode;
    total: number;
    matched: number;
    mismatched: number;
    errored: number;
    cases: { test_case_id: string }[];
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
}

/**
 * GET /api/runs/{id}/evidence. The reports are `unknown` because the backend
 * also returns old reports without a schema_version, in any shape.
 */
export interface EvidenceView {
    evidence: unknown;
    verification: unknown;
    mutation: unknown;
    stale: boolean;
    stale_reasons: string[];
}
