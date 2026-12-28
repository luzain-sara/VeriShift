import * as vscode from 'vscode';
import { VeriShiftApiClient } from '../api/client';
import { ApiError, errorMessage, errorTitle } from '../api/request';
import { deploymentStatus } from '../services/deploymentReport';

// The backend lists deployments per run, so only the newest runs are asked.
const RECENT_RUNS = 20;

export class DeploymentHistoryProvider
    implements vscode.TreeDataProvider<vscode.TreeItem> {

    private readonly changed = new vscode.EventEmitter<void>();
    readonly onDidChangeTreeData = this.changed.event;

    constructor(private readonly api: VeriShiftApiClient) {}

    refresh(): void {
        this.changed.fire();
    }

    getTreeItem(element: vscode.TreeItem): vscode.TreeItem {
        return element;
    }

    async getChildren(element?: vscode.TreeItem): Promise<vscode.TreeItem[]> {
        if (element) {
            return [];
        }
        try {
            const runs = [...await this.api.getRuns()]
                .sort((a, b) => b.id - a.id)
                .slice(0, RECENT_RUNS);
            const found = (await Promise.all(runs.map(
                (run) => this.api.deployments.forRun(run.id)))).flat();
            if (found.length === 0) {
                return [new vscode.TreeItem('No deployments yet')];
            }
            return found.sort((a, b) => b.id - a.id).map((deployment) => {
                const item = new vscode.TreeItem(
                    `Deployment ${deployment.id} (run ${deployment.run_id})`);
                item.description = deploymentStatus(deployment);
                item.tooltip = deployment.directory ?? 'Not uploaded';
                item.iconPath = new vscode.ThemeIcon(
                    deployment.status === 'deployed' && deployment.current
                        ? 'pass' : 'warning');
                item.command = {
                    command: 'verishift.showDeployment',
                    title: 'Show Deployment',
                    arguments: [deployment.id]
                };
                return item;
            });
        } catch (error) {
            const missing = error instanceof ApiError && error.status === 404;
            const item = new vscode.TreeItem(
                missing ? 'Deployment not available' : errorTitle(error));
            item.tooltip = errorMessage(error);
            item.iconPath = new vscode.ThemeIcon('warning');
            return [item];
        }
    }
}
