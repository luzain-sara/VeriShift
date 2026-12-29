// Shapes of docs/workflow/API.md. Only the fields this extension uses.
export interface WorkflowStep {
    job: string;
    step: string;
    program: string;
    /** completed, bypassed, not_executed, abended, timeout, ... */
    status: string;
    /** succeeded, skipped_condition, not_reached, missing_output, ... */
    state: string;
    reason: string | null;
    rc: number | null;
    duration_ms: number;
    stdout: string;
    stderr: string;
    execution_mode: 'docker' | 'mock' | null;
    /** DD name -> content after the step. */
    outputs: { [dd: string]: string };
}

export interface WorkflowRun {
    id: number;
    side: 'cobol' | 'python';
    has_candidate: boolean;
    /** generated (the backend's model), submitted (a caller) or original. */
    origin?: string;
    stage?: string;
    modules?: { [program: string]: string } | null;
    problems?: unknown[] | null;
    /** queued, running, completed, failed or incomplete. */
    status: string;
    environment: string;
    progress: { done: number; total: number };
    steps: WorkflowStep[];
    datasets: { [dsn: string]: { content: string; from: string | null } };
    error_code: string | null;
    candidate_sha256: string | null;
}

export interface WorkflowRunSummary {
    id: number;
    snapshot_id: number;
    status: string;
    has_candidate: boolean;
    /** A COBOL run can carry a candidate too; only "python" ran it. */
    side: 'cobol' | 'python';
    origin?: string | null;
    parent_run_id?: number | null;
    candidate_sha256?: string | null;
    plan_sha256?: string;
    scenario_sha256?: string;
    created_at?: string;
}

export interface WorkflowPreview {
    snapshot_id: number;
    supported: boolean;
    plan: { steps: { step_id: string; job_id: string }[] } | null;
    problems: string[];
}

/** One set of inputs. A dataset is supplied (maybe empty) or absent: no file at all. */
export interface Scenario {
    id: string;
    datasets: { [dsn: string]: string };
    absent?: string[];
}

export interface NewWorkflowRun {
    project_id: number;
    snapshot_id?: number;
    side: 'cobol' | 'python';
    datasets?: { [dsn: string]: string };
    /** Runs that run's stored Python again, without a model. */
    candidate_run_id?: number;
    /** The same on both sides, so the backend can compare them. */
    scenario_id?: string;
    /** Dataset names, not DD names, to run with no file at all. */
    absent_datasets?: string[];
}

export interface NewModernization {
    snapshot_id: number;
    datasets?: { [dsn: string]: string };
    scenario_id?: string;
}

/** The stored run, as comparison and repair need it (GET /api/workflow-runs/{id}). */
export interface StoredRun extends WorkflowRunSummary {
    scenario?: Scenario;
    candidate?: {
        plan?: {
            steps: {
                step_id: string;
                program: string;
                bindings: { dd: string; dataset?: string | null }[];
            }[];
        };
    };
    execution?: {
        steps: { step_id: string; stdout: string; outputs: { [dd: string]: string } }[];
        final_datasets: { [dsn: string]: string };
    } | null;
    modules?: { [program: string]: string } | null;
}

export type Verdict = 'match' | 'mismatch' | 'inconclusive';

/** GET /api/workflow-runs/{python}/parity (docs/v2/WORKFLOW_LIFECYCLE_API.md). */
export interface WorkflowParity {
    run_id: number;
    reference_run_id: number;
    scenario_id: string;
    candidate_sha256: string;
    execution_mode: 'docker' | 'mock';
    verdict: Verdict;
    order_preserved: boolean | null;
    first_divergence: string | null;
    steps: {
        step_id: string;
        verdict: Verdict;
        differing: string[];
        role: 'first_divergence' | 'root_cause_candidate' | 'propagated' | null;
        reference: { status: string; return_code: number | null };
        candidate: { status: string; return_code: number | null };
    }[];
    final_datasets: { [dsn: string]: Verdict };
}

/** POST /api/workflow-runs/{python}/repair (only the fields used here). */
export interface WorkflowRepair {
    id: number;
    parent_run_id: number;
    step_id: string;
    program: string;
    reason: string;
    previous_candidate_sha256: string;
    candidate_sha256: string;
    evidence: { differs_in?: string[] };
}

/** GET /api/workflow-runs/{child}/judgement. */
export interface WorkflowJudgement {
    run_id: number;
    parent_run_id: number;
    candidate_sha256: string;
    parent_candidate_sha256: string;
    decision: 'incomplete' | 'rejected' | 'awaiting_review';
    all_scenarios_match: boolean;
    review_eligible: boolean;
    execution_mode: 'docker' | 'mock' | null;
    regressions: string[];
    target_still_differs: string[];
    // Described only in the document, not typed in the OpenAPI schema.
    unresolved: {
        scenario_id: string;
        step_id?: string;
        dataset?: string;
        order_preserved?: boolean | null;
        verdict: string;
    }[];
    missing: {
        scenario_id: string;
        scenario_sha256: string;
        candidate: 'before' | 'after';
        side: 'cobol' | 'python';
    }[];
}

/** GET /api/workflow-runs/{id}/review: the backend alone decides eligibility. */
export interface WorkflowReviewState {
    run_id: number;
    snapshot_id: number;
    candidate_sha256: string;
    eligible: boolean;
    evidence_revision: string;
    human_decision: 'approve' | 'reject' | null;
    blockers: { code: string; scenario_id?: string; input_sha256?: string; run_id?: string }[];
    required_scenarios: {
        scenario_id: string;
        input_sha256: string;
        sources: string[];
        datasets: { [dsn: string]: string };
        absent?: string[];
        python_run_id: number | null;
        cobol_run_id: number | null;
        verdict: Verdict | null;
    }[];
    reviews: WorkflowReviewRecord[];
}

export interface WorkflowReviewRecord {
    reviewer: string;
    decision: 'approve' | 'reject' | 'edit';
    comment: string;
    created_at: string;
}

/** POST /api/workflow-runs/{id}/edit. */
export interface WorkflowEditQueued {
    id: number;
    changed_programs: string[];
    previous_candidate_sha256: string;
    candidate_sha256: string;
}
