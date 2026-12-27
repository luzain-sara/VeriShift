import { Capabilities, Deployment, Job } from '../models/deployment';
import { Send } from './projects';
import { ApiError } from './request';

// The backend allows two minutes for an upload, then reads the file back.
const TIMEOUT_MS = 150_000;

/** Deployment and job routes. All mainframe work happens in the backend. */
export class DeploymentsApi {
    constructor(private readonly send: Send) {}

    async capabilities(): Promise<Capabilities> {
        try {
            return await this.call('/api/mainframe/capabilities') as Capabilities;
        } catch (error) {
            if (error instanceof ApiError && error.status === 404) {
                throw new ApiError(
                    'http',
                    'This backend has no deployment support yet.', 404);
            }
            throw error;
        }
    }

    async forRun(runId: number): Promise<Deployment[]> {
        return await this.call(`/api/runs/${runId}/deployments`) as Deployment[];
    }

    async get(id: number): Promise<Deployment> {
        return await this.call(`/api/deployments/${id}`) as Deployment;
    }

    /** Records what would be deployed. Nothing reaches the mainframe. */
    async plan(runId: number, sha: string, person: string): Promise<Deployment> {
        return await this.call(`/api/runs/${runId}/deployments`, {
            expected_candidate_sha256: sha,
            requested_by: person
        }) as Deployment;
    }

    /** Uploads. Call only after the user has confirmed. */
    async approve(id: number, sha: string, person: string): Promise<Deployment> {
        return await this.call(`/api/deployments/${id}/approve`, {
            approver: person,
            expected_candidate_sha256: sha,
            confirm: true
        }) as Deployment;
    }

    async verify(id: number): Promise<Deployment> {
        return await this.call(`/api/deployments/${id}/verify`, {}) as Deployment;
    }

    /** Submits a job. Call only after the user has confirmed. */
    async execute(id: number, testCaseId: string, person: string): Promise<Job> {
        return await this.call(`/api/deployments/${id}/executions`, {
            test_case_id: testCaseId,
            requested_by: person,
            confirm: true
        }) as Job;
    }

    /** Submits a job. Call only after the user has confirmed. */
    async submitMember(member: string, person: string): Promise<Job> {
        return await this.call('/api/mainframe/jobs',
            { member, requested_by: person, confirm: true }) as Job;
    }

    async jobs(): Promise<Job[]> {
        return await this.call('/api/mainframe/jobs') as Job[];
    }

    async job(id: number): Promise<Job> {
        return await this.call(`/api/mainframe/jobs/${id}`) as Job;
    }

    /** Asks the mainframe about the job. */
    async refreshJob(id: number): Promise<Job> {
        return await this.call(`/api/mainframe/jobs/${id}/refresh`, {}) as Job;
    }

    private call(path: string, body?: unknown): Promise<unknown> {
        return this.send(path, body, TIMEOUT_MS);
    }
}
