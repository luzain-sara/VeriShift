
import * as vscode from 'vscode';
import { VeriShiftApiClient } from '../api/client';
import { errorMessage, errorTitle } from '../api/request';
import { VerificationRun } from '../models/run';
import { describeRun } from './runDetails';

export type RunsResult =
    | { ok: true; runs: VerificationRun[] }
    | { ok: false; title: string; message: string };

/** A run in the list. Expanding it shows its details. */
export class RunItem extends vscode.TreeItem {
    constructor(readonly run: VerificationRun) {
        super(
            run.name || `Run ${run.id}`,
            vscode.TreeItemCollapsibleState.Collapsed
        );
        // A stable id keeps the run expanded when the list is refreshed.
        this.id = `run-${run.id}`;
        // Lets package.json attach menu entries to runs only.
        this.contextValue = 'verishift.run';
    }
}

export class VerificationRunsProvider
    implements vscode.TreeDataProvider<vscode.TreeItem> {

    // The latest load. The tree and the refresh command share it, so they
    // always report the same outcome from one request.
    private latest: Promise<RunsResult> | undefined;

    constructor(private readonly apiClient: VeriShiftApiClient) {}

    private readonly onDidChangeTreeDataEmitter =
        new vscode.EventEmitter<void>();

    readonly onDidChangeTreeData =
        this.onDidChangeTreeDataEmitter.event;

    getTreeItem(element: vscode.TreeItem): vscode.TreeItem {
        return element;
    }

    async getChildren(element?: vscode.TreeItem): Promise<vscode.TreeItem[]> {
        if (element) {
            return element instanceof RunItem
                ? this.getDetails(element.run.id)
                : [];
        }

        const result = await (this.latest ??= this.load());

        if (result.ok) {
            const runs = result.runs;

            if (runs.length === 0) {
                const emptyItem = new vscode.TreeItem(
                    'No verification runs yet',
                    vscode.TreeItemCollapsibleState.None
                );

                emptyItem.description = 'Backend connected';
                emptyItem.iconPath = new vscode.ThemeIcon('beaker');

                return [emptyItem];
            }

            return runs.map((run: VerificationRun) => {
                const item = new RunItem(run);

                item.description = run.status;
                item.tooltip = `Run ID: ${run.id}\nCreated: ${run.created_at}`;

                item.iconPath = new vscode.ThemeIcon(
                    // Not a tick: a finished run may have failed verification.
                    run.status === 'completed' ? 'circle-filled' :
                    run.status === 'failed' ? 'error' :
                    run.status === 'running' ? 'sync~spin' :
                    'circle-outline'
                );

                return item;
            });

        } else {
            return [errorItem(result.title, result.message)];
        }
    }

    private async getDetails(runId: number): Promise<vscode.TreeItem[]> {
        try {
            const [run, evidence] = await Promise.all([
                this.apiClient.getRun(runId),
                this.apiClient.getEvidence(runId)
            ]);

            return describeRun(run, evidence).map((row) => {
                const item = new vscode.TreeItem(
                    row.label,
                    vscode.TreeItemCollapsibleState.None
                );
                item.description = row.description;
                item.tooltip = row.tooltip;
                item.iconPath = new vscode.ThemeIcon(row.icon);
                if (row.shows) {
                    item.command = {
                        command: 'verishift.openRunPage',
                        title: 'Open',
                        arguments: [runId, row.shows]
                    };
                }
                return item;
            });
        } catch (error) {
            return [errorItem(errorTitle(error), errorMessage(error))];
        }
    }

    /** Loads the runs again, redraws the view and reports how it went. */
    refresh(): Promise<RunsResult> {
        const result = this.load();
        this.latest = result;
        this.onDidChangeTreeDataEmitter.fire();
        return result;
    }

    /** Never rejects: a failure is part of the result. */
    private async load(): Promise<RunsResult> {
        try {
            return { ok: true, runs: await this.apiClient.getRuns() };
        } catch (error) {
            return {
                ok: false,
                title: errorTitle(error),
                message: errorMessage(error)
            };
        }
    }
}

function errorItem(title: string, message: string): vscode.TreeItem {
    const item = new vscode.TreeItem(
        title,
        vscode.TreeItemCollapsibleState.None
    );
    item.tooltip = message;
    item.iconPath = new vscode.ThemeIcon('warning');
    return item;
}
