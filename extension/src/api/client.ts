
import * as vscode from 'vscode';
import { EvidenceView, VerificationRun } from '../models/run';
import { ApiError, getJson } from './request';

const DEFAULT_TIMEOUT_MS = 10_000;
// The health route asks Docker for its status, which can be slow.
const HEALTH_TIMEOUT_MS = 30_000;

export class VeriShiftApiClient {
    private get baseUrl(): string {
        const config = vscode.workspace.getConfiguration('verishift');
        return config.get<string>(
            'apiBaseUrl',
            'http://localhost:8000'
        ).replace(/\/+$/, '');
    }

    async getHealth(): Promise<unknown> {
        return getJson(this.baseUrl, '/api/health', HEALTH_TIMEOUT_MS);
    }

    async getRuns(): Promise<VerificationRun[]> {
        const runs = await getJson(
            this.baseUrl,
            '/api/runs',
            DEFAULT_TIMEOUT_MS
        );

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
        return getJson(
            this.baseUrl,
            `/api/runs/${id}`,
            DEFAULT_TIMEOUT_MS
        ) as Promise<VerificationRun>;
    }

    async getEvidence(id: number): Promise<EvidenceView> {
        return getJson(
            this.baseUrl,
            `/api/runs/${id}/evidence`,
            DEFAULT_TIMEOUT_MS
        ) as Promise<EvidenceView>;
    }
}
