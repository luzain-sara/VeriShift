// Shapes of backend/app/routers/deployments.py (branch feature/engine).

export interface Capabilities {
    /** Null unless the Zowe adapter has a USS folder configured. */
    uss_root: string | null;
    deploy: boolean;
    run_python: boolean;
    jcl_members: string[];
    /** A label set on the Zowe adapter; "stand-in" means no mainframe. */
    environment?: string | null;
    problem: string | null;
}

export interface Deployment {
    id: number;
    run_id: number;
    status: 'planned' | 'deploying' | 'deployed' | 'integrity_failed' | 'failed';
    candidate_sha256: string;
    host: string;
    environment?: string | null;
    directory: string | null;
    files: { name: string; sha256: string; size: number }[];
    integrity: { result: 'match' | 'mismatch'; checked_at: string } | null;
    requested_by: string;
    approved_by: string | null;
    error_code: string | null;
    created_at: string;
    /** False when the run's candidate, suite or evidence has changed since. */
    current: boolean;
}

export interface Job {
    id: number;
    kind: 'python' | 'jcl_member';
    deployment_id: number | null;
    test_case_id: string | null;
    member: string | null;
    environment?: string | null;
    jobname: string | null;
    jobid: string | null;
    status: 'submitting' | 'submitted' | 'active' | 'finished' | 'failed';
    retcode: string | null;
    spool: { stepname: string; ddname: string; content: string; truncated: boolean }[];
    parity: {
        verdict: 'match' | 'mismatch' | 'error';
        channels: string[];
        diffs: {
            channel: string;
            line: number | null;
            expected: string | null;
            actual: string | null;
        }[];
    } | null;
    requested_by: string;
    error_code: string | null;
    created_at: string;
}
