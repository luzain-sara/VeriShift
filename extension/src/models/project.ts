// Shapes of the v2 project API: backend/app/routers/projects.py.

export interface Project {
    id: number;
    name: string;
    description: string;
}

export interface Snapshot {
    id: number;
    file_count: number;
}

export interface ProjectDetail extends Project {
    snapshots: Snapshot[];
}

export interface ProjectFile {
    path: string;
    kind: 'program' | 'copybook';
    size_bytes: number;
}

export interface SourceFile {
    path: string;
    content: string;
}

export interface ImportResult {
    snapshot: Snapshot;
    created: boolean;
}

export interface DependencyIssue {
    path: string;
    line: number;
    message: string;
    blocking: boolean;
}

export interface ModuleDependencies {
    path: string;
    supported: boolean;
    explanation: string;
    used_files: string[];
    issues: DependencyIssue[];
}

export interface MainframeStatus {
    configured: boolean;
    host: string | null;
    allowed_datasets: string[];
    problem: string | null;
}

export interface MainframeList {
    names: string[];
    /** True when the backend cut the list off, so there may be more. */
    truncated: boolean;
}

export interface MainframeCapabilities {
    /** Null unless the Zowe adapter has a USS folder configured. */
    uss_root: string | null;
    problem: string | null;
}

export interface UssEntry {
    name: string;
    type: 'directory' | 'file' | 'other';
    size: number;
}

export interface MainframeSource {
    dataset: string;
    members: string[];
    kind: 'program' | 'copybook';
}
