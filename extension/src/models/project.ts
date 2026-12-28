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

export interface DatasetDetail {
    name: string;
    dsorg?: string | null;
    recfm?: string | null;
    lrecl?: number | string | null;
    organization?: 'partitioned' | 'sequential' | 'unsupported' | 'unknown';
}

/** A dataset or member as bytes (docs/v2/DATASET_CONTENT.md on the backend). */
export interface DatasetContent {
    dataset: string;
    member: string | null;
    dsorg: string | null;
    recfm: string | null;
    lrecl: number | null;
    mode: 'record' | 'binary';
    content: string;
    byte_length: number;
    sha256: string;
    record_lengths: number[] | null;
    framed_sha256: string | null;
    source_encoding: string | null;
    encoding_provenance: string;
    source: string;
}

export interface MainframeList {
    names: string[];
    /** Attributes per dataset, from backends that send them. */
    details?: DatasetDetail[];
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
    /** Left out for a sequential dataset, which has none. */
    members?: string[];
    /** "data" is stored as bytes, apart from the source snapshot. */
    kind: 'program' | 'copybook' | 'data';
}

/** Stored bytes. The workflow runner does not use them. */
export interface DataArtifact {
    id: number;
    path: string;
    dataset: string;
    member: string | null;
    recfm: string | null;
    lrecl: number | null;
    byte_length: number;
    sha256: string;
    execution_supported: boolean;
}

export interface MainframeImportResult {
    /** Null when only data was imported. */
    snapshot: Snapshot | null;
    created: boolean;
    files: unknown[];
    data_artifacts?: DataArtifact[];
}
