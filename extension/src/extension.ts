import * as vscode from 'vscode';
import { VerificationRunsProvider } from './views/VerificationRunsProvider';
import { VeriShiftApiClient } from './api/client';
import { errorMessage } from './api/request';
import { RunSourceProvider } from './views/RunSourceProvider';
import { SourceKind } from './views/runDetails';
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
    const sourceProvider = new RunSourceProvider(apiClient);
    const sourceRegistration =
        vscode.workspace.registerTextDocumentContentProvider(
            RunSourceProvider.scheme,
            sourceProvider
        );

    // Used by the rows under a run. It needs arguments, so it is not listed
    // in package.json and does not appear in the Command Palette.
    const openSourceCommand = vscode.commands.registerCommand(
        'verishift.openRunSource',
        async (runId: number, kind: SourceKind) => {
            try {
                await sourceProvider.open(runId, kind);
            } catch (error) {
                vscode.window.showErrorMessage(
                    `VeriShift: ${errorMessage(error)}`
                );
            }
        }
    );

    const refreshRunsCommand = vscode.commands.registerCommand(
    'verishift.refreshRuns',
    async () => {
        const result = await runsProvider.refresh();
        if (result.ok) {
            sourceProvider.refreshOpenDocuments();
        }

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
    openSourceCommand,
    sourceRegistration,
    runsView
);
}

export function deactivate(): void {
    console.log('VeriShift Connect extension deactivated.');
}
