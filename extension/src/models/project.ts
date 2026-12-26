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
