// Shapes of docs/workflow/CONTRACT.md. Only the fields this extension uses.
export interface WorkflowStep {
    job: string;
    step: string;
    program: string;
    /** succeeded, skipped_condition, not_reached, compile_error, abended, ... */
    state: string;
    reason: string | null;
    rc: number | null;
    duration_ms: number;
    stdout: string;
    stderr: string;
    execution_mode: 'docker' | 'mock' | null;
    outputs: { dsn: string; content: string }[];
}

export interface WorkflowRun {
    id: number;
    lane: 'original' | 'modernized';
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
    lane: string;
    status: string;
}

export interface WorkflowPreview {
    snapshot_id: number;
    supported: boolean;
    plan: { jobs: { name: string }[] } | null;
    issues: { message: string; path?: string | null; line?: number | null }[];
}

export type NewWorkflowRun = {
    project_id: number;
    snapshot_id?: number;
    inputs?: { [dsn: string]: string };
} & ({ lane: 'original' } | { lane: 'modernized'; candidate_run_id: number });
