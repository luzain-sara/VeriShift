import * as vscode from 'vscode';
import { VerificationRunsProvider } from './views/VerificationRunsProvider';
import { VeriShiftApiClient } from './api/client';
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
                `Cannot connect to VeriShift backend: ${String(error)}`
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

    const runsProvider = new VerificationRunsProvider();

    const runsView = vscode.window.createTreeView(
        'verishift.runs',
        {
            treeDataProvider: runsProvider
        }
    );
    const refreshRunsCommand = vscode.commands.registerCommand(
    'verishift.refreshRuns',
    () => {
        runsProvider.refresh();
        vscode.window.showInformationMessage(
            'Verification runs refreshed.'
        );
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
