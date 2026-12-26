import {
    ImportResult,
    ModuleDependencies,
    Project,
    ProjectDetail,
    ProjectFile,
    SourceFile
} from '../models/project';
import { ApiError } from './request';

/** How a request is sent; VeriShiftApiClient provides it. */
export type Send = (path: string, body?: unknown) => Promise<unknown>;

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
