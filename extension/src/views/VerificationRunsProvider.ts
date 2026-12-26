
import * as vscode from 'vscode';
import {
    VeriShiftApiClient,
    VerificationRun
} from '../api/client';

export class VerificationRunsProvider
    implements vscode.TreeDataProvider<vscode.TreeItem> {

    private readonly apiClient = new VeriShiftApiClient();

    private readonly onDidChangeTreeDataEmitter =
        new vscode.EventEmitter<void>();

    readonly onDidChangeTreeData =
        this.onDidChangeTreeDataEmitter.event;

    getTreeItem(element: vscode.TreeItem): vscode.TreeItem {
        return element;
    }

    async getChildren(): Promise<vscode.TreeItem[]> {
        try {
            const runs = await this.apiClient.getRuns();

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
                const item = new vscode.TreeItem(
                    run.name || `Run ${run.id}`,
                    vscode.TreeItemCollapsibleState.None
                );

                item.description = run.status;
                item.tooltip = `Run ID: ${run.id}\nCreated: ${run.created_at}`;

                item.iconPath = new vscode.ThemeIcon(
                    run.status === 'completed' ? 'check' :
                    run.status === 'failed' ? 'error' :
                    run.status === 'running' ? 'sync~spin' :
                    'circle-outline'
                );

                return item;
            });

        } catch (error) {
            const errorItem = new vscode.TreeItem(
                'Unable to load verification runs',
                vscode.TreeItemCollapsibleState.None
            );

            errorItem.description = String(error);
            errorItem.iconPath = new vscode.ThemeIcon('warning');

            return [errorItem];
        }
    }

    refresh(): void {
        this.onDidChangeTreeDataEmitter.fire();
    }
}
