import * as vscode from 'vscode';
import {
    EvidenceView,
    Review,
    ReviewDecision,
    RunProgress,
    TestCase,
    VerificationRun
} from '../models/run';
import { ProjectsApi } from './projects';
import { ApiError, requestJson } from './request';

const DEFAULT_TIMEOUT_MS = 10_000;
// The health route asks Docker for its status, which can be slow.
const HEALTH_TIMEOUT_MS = 30_000;

/** Pasted COBOL, or (v2 backend) a program in a project snapshot. */
export type RunSource =
    | { cobol_source: string }
    | { project_id: number; snapshot_id: number; module_path: string };

export type NewRun = RunSource & {
    name: string;
    test_cases?: TestCase[];
};

export class VeriShiftApiClient {
    /** getToken returns the access token stored for a backend address. */
    constructor(
        private readonly getToken: (
            baseUrl: string
        ) => PromiseLike<string | undefined> = async () => undefined
    ) {}

    readonly projects = new ProjectsApi(
        (path, body) => this.request(path, body));

    get baseUrl(): string {
        const config = vscode.workspace.getConfiguration('verishift');
        return config.get<string>(
            'apiBaseUrl',
            'http://localhost:8000'
        ).replace(/\/+$/, '');
    }

    async getHealth(): Promise<unknown> {
        return this.request('/api/health', undefined, HEALTH_TIMEOUT_MS);
    }

    async getRuns(): Promise<VerificationRun[]> {
        const runs = await this.request('/api/runs');

        if (!Array.isArray(runs)) {
            throw new ApiError(
                'invalid-response',
                `${this.baseUrl} did not return a list of runs. ` +
                'Is it the VeriShift backend?'
            );
        }

        return runs as VerificationRun[];
    }

    async getRun(id: number): Promise<VerificationRun> {
        return await this.request(`/api/runs/${id}`) as VerificationRun;
    }

    async getProgress(id: number): Promise<RunProgress> {
        return await this.request(`/api/runs/${id}/progress`) as RunProgress;
    }

    async getEvidence(id: number): Promise<EvidenceView> {
        return await this.request(`/api/runs/${id}/evidence`) as EvidenceView;
    }

    async getReviews(id: number): Promise<Review[]> {
        return await this.request(`/api/runs/${id}/reviews`) as Review[];
    }

    async createRun(run: NewRun): Promise<VerificationRun> {
        return await this.request('/api/runs', run) as VerificationRun;
    }

    /** Replaces the Python. The backend clears the evidence of the old one. */
    async editCandidate(
        id: number,
        edit: {
            python_source: string;
            editor: string;
            comment: string;
            /** A v2 backend refuses if the Python is no longer this one. */
            expected_candidate_sha256?: string;
        }
    ): Promise<{ run: VerificationRun; reverification: string }> {
        return await this.request(`/api/runs/${id}/candidate`, edit) as
            { run: VerificationRun; reverification: string };
    }

    async addReview(
        id: number,
        review: {
            reviewer: string;
            decision: ReviewDecision;
            comment: string;
            expected_candidate_sha256?: string;
        }
    ): Promise<Review> {
        return await this.request(`/api/runs/${id}/reviews`, {
            ...review,
            target: 'candidate'
        }) as Review;
    }

    private async request(
        path: string,
        body?: unknown,
        timeoutMs = DEFAULT_TIMEOUT_MS
    ): Promise<unknown> {
        const baseUrl = this.baseUrl;
        const token = await this.getToken(baseUrl);
        return requestJson(baseUrl, path, timeoutMs, { body, token });
    }
}
