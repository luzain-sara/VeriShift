import * as vscode from 'vscode';
import { VerificationRunsProvider } from './views/VerificationRunsProvider';
import { VeriShiftApiClient } from './api/client';
import { errorMessage } from './api/request';
export function activate(context: vscode.ExtensionContext): void {
    const apiClient = new VeriShiftApiClient();

const checkBackendCommand = vscode.commands.registerCommand(
    'verishift.checkBackend',
    async () => {
        try {
            const health = await apiClient.getHealth();

            vscode.window.showInformationMessage(
                `VeriShift backend is connected! ${JSON.stringify(health)}`
            );
        } catch (error) {
            vscode.window.showErrorMessage(
                `VeriShift: ${errorMessage(error)}`
            );
        }
    }
);


    console.log('VeriShift Connect extension is now active.');

    const helloCommand = vscode.commands.registerCommand(
        'verishift.helloWorld',
        () => {
            vscode.window.showInformationMessage(
                'VeriShift Connect is ready!'
            );
        }
    );

    const runsProvider = new VerificationRunsProvider(apiClient);

    const runsView = vscode.window.createTreeView(
        'verishift.runs',
        {
            treeDataProvider: runsProvider
        }
    );
    const refreshRunsCommand = vscode.commands.registerCommand(
    'verishift.refreshRuns',
    async () => {
        const result = await runsProvider.refresh();

        if (result.ok) {
            vscode.window.showInformationMessage(
                'Verification runs refreshed.'
            );
        } else {
            vscode.window.showErrorMessage(
                `VeriShift: ${result.message}`
            );
        }
    }
);
    context.subscriptions.push(
    helloCommand,
    checkBackendCommand,
    refreshRunsCommand,
    runsView
);
}

export function deactivate(): void {
    console.log('VeriShift Connect extension deactivated.');
}
