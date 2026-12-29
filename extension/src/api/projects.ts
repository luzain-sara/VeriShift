import {
    ImportResult,
    MainframeCapabilities,
    DatasetContent,
    MainframeImportResult,
    MainframeList,
    MainframeSource,
    MainframeStatus,
    ModuleDependencies,
    Project,
    ProjectDetail,
    ProjectFile,
    SourceFile,
    UssEntry
} from '../models/project';
import {
    NewModernization,
    NewWorkflowRun,
    StoredRun,
    WorkflowJudgement,
    WorkflowParity,
    WorkflowPreview,
    WorkflowRepair,
    WorkflowEditQueued,
    WorkflowReviewRecord,
    WorkflowReviewState,
    WorkflowRun,
    WorkflowRunSummary
} from '../models/workflow';
import { ApiError } from './request';

/** How a request is sent; VeriShiftApiClient provides it. */
export type Send = (
    path: string,
    body?: unknown,
    timeoutMs?: number
) => Promise<unknown>;

// The backend waits for the mainframe, up to two minutes for an import.
const MAINFRAME_TIMEOUT_MS = 130_000;
// Repair answers only after the model has.
export const REPAIR_TIMEOUT_MS = 10 * 60_000;

/** The project routes, which only the v2 backend has. */
export class ProjectsApi {
    constructor(private readonly send: Send) {}

    async list(): Promise<Project[]> {
        try {
            return await this.send('/api/projects') as Project[];
        } catch (error) {
            if (error instanceof ApiError && error.status === 404) {
                throw new ApiError(
                    'http',
                    'This backend has no project support. ' +
                    'Projects need the VeriShift v2 backend.',
                    404
                );
            }
            throw error;
        }
    }

    /** Says whether the backend has a mainframe profile; makes no connection. */
    async mainframeStatus(): Promise<MainframeStatus> {
        return await this.send('/api/mainframe/status') as MainframeStatus;
    }

    /** Connects and signs in. The credentials stay on the backend. */
    async testMainframe(): Promise<{ host: string; datasets_visible: number }> {
        return await this.send(
            '/api/mainframe/test', {}, MAINFRAME_TIMEOUT_MS
        ) as { host: string; datasets_visible: number };
    }

    async datasets(): Promise<MainframeList> {
        const answer = await this.send(
            '/api/mainframe/datasets', undefined, MAINFRAME_TIMEOUT_MS
        ) as { datasets: string[]; truncated: boolean; details?: MainframeList['details'] };
        return {
            names: answer.datasets, truncated: answer.truncated,
            ...(answer.details ? { details: answer.details } : {})
        };
    }

    async members(dataset: string): Promise<MainframeList> {
        const answer = await this.send(
            `/api/mainframe/datasets/${encodeURIComponent(dataset)}/members`,
            undefined, MAINFRAME_TIMEOUT_MS
        ) as { members: string[]; truncated: boolean };
        return { names: answer.members, truncated: answer.truncated };
    }

    /** The exact bytes of a sequential dataset, or of one member. */
    async datasetContent(
        dataset: string, member?: string, mode: 'record' | 'binary' = 'record'
    ): Promise<DatasetContent> {
        const path = `/api/mainframe/datasets/${encodeURIComponent(dataset)}` +
            (member ? `/members/${encodeURIComponent(member)}` : '') +
            `/content?mode=${mode}`;
        try {
            return await this.send(path, undefined, MAINFRAME_TIMEOUT_MS) as DatasetContent;
        } catch (error) {
            if (error instanceof ApiError && error.status === 404 && !error.code) {
                throw new ApiError('http',
                    'This backend cannot retrieve dataset bytes yet.', 404, 'route_missing');
            }
            throw error;
        }
    }

    /** What the mainframe path can do; contacts only the backend's adapter. */
    async capabilities(): Promise<MainframeCapabilities> {
        return await this.send(
            '/api/mainframe/capabilities', undefined, MAINFRAME_TIMEOUT_MS
        ) as MainframeCapabilities;
    }

    async uss(path: string): Promise<{ entries: UssEntry[]; truncated: boolean }> {
        return await this.send(
            `/api/mainframe/uss?path=${encodeURIComponent(path)}`,
            undefined, MAINFRAME_TIMEOUT_MS
        ) as { entries: UssEntry[]; truncated: boolean };
    }

    // The two reads below are proposed routes: see docs/API_REQUESTS.md.

    /** One member's text, without storing it anywhere. */
    async member(dataset: string, member: string): Promise<string> {
        return this.read(
            `/api/mainframe/datasets/${encodeURIComponent(dataset)}` +
            `/members/${encodeURIComponent(member)}`);
    }

    async ussFile(path: string): Promise<string> {
        return this.read(
            `/api/mainframe/uss/file?path=${encodeURIComponent(path)}`);
    }

    private async read(path: string): Promise<string> {
        try {
            const answer = await this.send(
                path, undefined, MAINFRAME_TIMEOUT_MS) as { content: string };
            return answer.content;
        } catch (error) {
            // A 404 with a code means the member or file does not exist.
            if (error instanceof ApiError && error.status === 404 &&
                !error.code) {
                throw new ApiError('http',
                    'This backend cannot show mainframe files yet.',
                    404, 'route_missing');
            }
            throw error;
        }
    }

    async importMainframe(
        id: number,
        sources: MainframeSource[]
    ): Promise<MainframeImportResult> {
        return await this.send(
            `/api/projects/${id}/import-zosmf`, { sources },
            MAINFRAME_TIMEOUT_MS
        ) as MainframeImportResult;
    }

    async create(name: string): Promise<Project> {
        return await this.send('/api/projects', { name }) as Project;
    }

    async get(id: number): Promise<ProjectDetail> {
        return await this.send(`/api/projects/${id}`) as ProjectDetail;
    }

    /** Stores the files as a new snapshot: all of them, or none. */
    async importFiles(id: number, files: SourceFile[]): Promise<ImportResult> {
        return await this.send(
            `/api/projects/${id}/import`, { files }) as ImportResult;
    }

    /** The backend's parsed plan of a snapshot, with what blocks running it. */
    async workflow(id: number, snapshotId: number): Promise<WorkflowPreview> {
        try {
            return await this.send(
                `/api/projects/${id}/workflow?snapshot_id=${snapshotId}`
            ) as WorkflowPreview;
        } catch (error) {
            if (error instanceof ApiError && error.status === 404) {
                throw new ApiError('http',
                    'This backend has no workflow support.', 404);
            }
            throw error;
        }
    }

    async createWorkflowRun(run: NewWorkflowRun): Promise<number> {
        return (await this.send('/api/workflow-runs', run) as { id: number }).id;
    }

    /** Sends every program to the backend's model; the id is a workflow run. */
    async modernizeWorkflow(
        id: number,
        request: NewModernization
    ): Promise<number> {
        return (await this.send(
            `/api/projects/${id}/workflow-modernizations`, request
        ) as { id: number }).id;
    }

    async workflowRun(id: number): Promise<WorkflowRun> {
        return await this.send(`/api/workflow-runs/${id}`) as WorkflowRun;
    }

    async workflowRuns(projectId: number): Promise<WorkflowRunSummary[]> {
        return await this.send(
            `/api/projects/${projectId}/workflow-runs`) as WorkflowRunSummary[];
    }

    /** The same route as workflowRun, with the fields comparison needs. */
    async storedRun(id: number): Promise<StoredRun> {
        return await this.send(`/api/workflow-runs/${id}`) as StoredRun;
    }

    async workflowParity(id: number, referenceId: number): Promise<WorkflowParity> {
        return await this.send(
            `/api/workflow-runs/${id}/parity?reference_run_id=${referenceId}`
        ) as WorkflowParity;
    }

    /** Never send this twice: it calls the model and stores a child run. */
    async repairWorkflow(id: number, body: {
        reference_run_id: number; expected_candidate_sha256: string;
    }): Promise<WorkflowRepair> {
        return await this.send(
            `/api/workflow-runs/${id}/repair`, body, REPAIR_TIMEOUT_MS
        ) as WorkflowRepair;
    }

    async workflowJudgement(id: number): Promise<WorkflowJudgement> {
        return await this.send(
            `/api/workflow-runs/${id}/judgement`) as WorkflowJudgement;
    }

    async workflowReview(id: number): Promise<WorkflowReviewState> {
        return await this.send(
            `/api/workflow-runs/${id}/review`) as WorkflowReviewState;
    }

    /** The two hashes must be the ones that were read and shown. */
    async addWorkflowReview(id: number, body: {
        reviewer: string; decision: 'approve' | 'reject'; comment: string;
        expected_candidate_sha256: string; expected_evidence_revision: string;
    }): Promise<WorkflowReviewRecord> {
        return await this.send(
            `/api/workflow-runs/${id}/reviews`, body) as WorkflowReviewRecord;
    }

    async editWorkflow(id: number, body: {
        editor: string; modules: { [program: string]: string }; comment: string;
        expected_candidate_sha256: string;
    }): Promise<WorkflowEditQueued> {
        return await this.send(
            `/api/workflow-runs/${id}/edit`, body) as WorkflowEditQueued;
    }

    async files(id: number, snapshotId: number): Promise<ProjectFile[]> {
        const answer = await this.send(
            `/api/projects/${id}/files?snapshot_id=${snapshotId}`
        ) as { files: ProjectFile[] };
        return answer.files;
    }

    async file(id: number, snapshotId: number, path: string): Promise<string> {
        const answer = await this.send(
            `/api/projects/${id}/files/content` +
            `?snapshot_id=${snapshotId}&path=${encodeURIComponent(path)}`
        ) as SourceFile;
        return answer.content;
    }

    async dependencies(
        id: number,
        snapshotId: number,
        modulePath: string
    ): Promise<ModuleDependencies> {
        const answer = await this.send(
            `/api/projects/${id}/dependencies?snapshot_id=${snapshotId}` +
            `&module_path=${encodeURIComponent(modulePath)}`
        ) as { module: ModuleDependencies };
        return answer.module;
    }
}
