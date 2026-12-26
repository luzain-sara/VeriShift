
import * as vscode from 'vscode';

export interface VerificationRun {
    id: number;
    name: string;
    status: 'pending' | 'running' | 'completed' | 'failed';
    created_at: string;
}

export class VeriShiftApiClient {
    private get baseUrl(): string {
        const config = vscode.workspace.getConfiguration('verishift');
        return config.get<string>(
            'apiBaseUrl',
            'http://localhost:8000'
        ).replace(/\/+$/, '');
    }

    async getHealth(): Promise<unknown> {
        return this.get('/api/health');
    }

    async getRuns(): Promise<VerificationRun[]> {
        return this.get('/api/runs') as Promise<VerificationRun[]>;
    }

    private async get(path: string): Promise<unknown> {
        const response = await fetch(`${this.baseUrl}${path}`);

        if (!response.ok) {
            throw new Error(
                `VeriShift API error: ${response.status} ${response.statusText}`
            );
        }

        return response.json();
    }
}
