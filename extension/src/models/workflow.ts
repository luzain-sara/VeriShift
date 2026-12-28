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
}

export interface WorkflowPreview {
    snapshot_id: number;
    supported: boolean;
    plan: { steps: { step_id: string; job_id: string }[] } | null;
    problems: string[];
}

export interface NewWorkflowRun {
    project_id: number;
    snapshot_id?: number;
    side: 'cobol' | 'python';
    datasets?: { [dsn: string]: string };
    /** Runs that run's stored Python again, without a model. */
    candidate_run_id?: number;
}

export interface NewModernization {
    snapshot_id: number;
    datasets?: { [dsn: string]: string };
    scenario_id?: string;
}
