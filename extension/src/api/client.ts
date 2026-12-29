import * as vscode from 'vscode';
import {
    EvidenceView,
    ExtractedRule,
    Review,
    ReviewDecision,
    RunProgress,
    TestCase,
    TestProposals,
    VerificationRun,
    CandidateVersions,
    RepairProposal
} from '../models/run';
import { DeploymentsApi } from './deployments';
import { ProjectsApi } from './projects';
import { ApiError, errorMessage, requestJson } from './request';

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
    /** Only when the user supplies the Python; else it is translated. */
    python_source?: string;
};

export class VeriShiftApiClient {
    /** getToken returns the access token stored for a backend address. */
    constructor(
        private readonly getToken: (
            baseUrl: string
        ) => PromiseLike<string | undefined> = async () => undefined,
        /** Told what was asked and how it went; never bodies or tokens. */
        private readonly log: (line: string, failed: boolean) => void =
            () => {}
    ) {}

    readonly projects = new ProjectsApi(
        (path, body, timeoutMs) => this.request(path, body, timeoutMs));

    readonly deployments = new DeploymentsApi(
        (path, body, timeoutMs) => this.request(path, body, timeoutMs));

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

    /** Only the v2 backend has this; older ones answer 404. */
    async getExtractedRules(id: number): Promise<ExtractedRule[]> {
        try {
            const answer = await this.request(
                `/api/runs/${id}/extracted-rules`) as { rules?: ExtractedRule[] };
            return answer.rules ?? [];
        } catch (error) {
            if (error instanceof ApiError && error.status === 404) {
                return [];
            }
            throw error;
        }
    }

    async getReviews(id: number): Promise<Review[]> {
        return await this.request(`/api/runs/${id}/reviews`) as Review[];
    }

    async createRun(run: NewRun): Promise<VerificationRun> {
        // The backend records which client sent the run; it does not verify it.
        return await this.request('/api/runs',
            { ...run, submitted_from: 'vscode' }) as VerificationRun;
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
            /** The evidence the user was shown. */
            expected_evidence_revision?: string;
        }
    ): Promise<Review> {
        return await this.request(`/api/runs/${id}/reviews`, {
            ...review,
            target: 'candidate'
        }) as Review;
    }

    async getRepairs(id: number): Promise<RepairProposal[]> {
        return await this.request(
            `/api/runs/${id}/repair-proposals`) as RepairProposal[];
    }

    /** Answers at once; poll getRepairs while it says "generating". */
    async proposeRepair(id: number, candidateSha256: string): Promise<RepairProposal> {
        return await this.request(`/api/runs/${id}/repair-proposals`, {
            expected_candidate_sha256: candidateSha256, background: true
        }) as RepairProposal;
    }

    async applyRepair(id: number, proposal: number, decision: {
        editor: string; expected_candidate_sha256: string; comment: string;
    }): Promise<{ reverification: string }> {
        return await this.request(
            `/api/runs/${id}/repair-proposals/${proposal}/apply`, decision) as
            { reverification: string };
    }

    async rejectRepair(id: number, proposal: number, editor: string): Promise<void> {
        await this.request(
            `/api/runs/${id}/repair-proposals/${proposal}/reject`, { editor });
    }

    async cancelRepair(id: number, proposal: number, editor: string): Promise<RepairProposal> {
        return await this.request(
            `/api/runs/${id}/repair-proposals/${proposal}/cancel`, { editor }) as RepairProposal;
    }

    async getVersions(id: number): Promise<CandidateVersions> {
        return await this.request(`/api/runs/${id}/versions`) as CandidateVersions;
    }

    async restoreVersion(id: number, version: number, body: {
        editor: string; expected_candidate_sha256: string;
    }): Promise<{ reverification: string }> {
        return await this.request(
            `/api/runs/${id}/versions/${version}/restore`, body) as
            { reverification: string };
    }

    /** Only newer backends have this. */
    async getTestProposals(id: number): Promise<TestProposals> {
        return await this.request(
            `/api/runs/${id}/test-proposals`) as TestProposals;
    }

    /** Translates a run that has no Python, without executing anything. */
    async translate(id: number): Promise<void> {
        await this.request(`/api/runs/${id}/translate`, { verify: false });
    }

    /** Verifies the current Python again. Only newer backends have this. */
    async reverify(id: number, candidateSha256: string): Promise<void> {
        await this.request(`/api/runs/${id}/reverify`,
            { expected_candidate_sha256: candidateSha256 });
    }

    private async request(
        path: string,
        body?: unknown,
        timeoutMs = DEFAULT_TIMEOUT_MS
    ): Promise<unknown> {
        const baseUrl = this.baseUrl;
        const token = await this.getToken(baseUrl);
        const what = `${body === undefined ? 'GET' : 'POST'} ${path}`;
        try {
            const answer = await requestJson(
                baseUrl, path, timeoutMs, { body, token });
            this.log(`${what}: ok`, false);
            return answer;
        } catch (error) {
            this.log(`${what}: ${errorMessage(error)}`, true);
            throw error;
        }
    }
}
