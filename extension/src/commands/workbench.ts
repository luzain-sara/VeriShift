import * as vscode from 'vscode';
import { VeriShiftApiClient } from '../api/client';
import { errorMessage } from '../api/request';
import { CopybookDefinitionProvider } from '../views/CopybookDefinitionProvider';
import { DeploymentHistoryProvider } from '../views/DeploymentHistoryProvider';
import { MainframeViews } from '../views/MainframeProvider';
import { RunSourceProvider } from '../views/RunSourceProvider';

/** Deployment history, copybook navigation and the status bar. */
export function registerWorkbench(
    api: VeriShiftApiClient,
    mainframe: MainframeViews,
    documents: RunSourceProvider
): vscode.Disposable[] {
    const history = new DeploymentHistoryProvider(api);

    const bar = vscode.window.createStatusBarItem(
        vscode.StatusBarAlignment.Left);
    bar.command = 'verishift.testMainframe';
    bar.tooltip = 'VeriShift mainframe. Click to test the connection.';
    const show = (signedIn?: string) => {
        bar.text = signedIn
            ? `$(pass) ${signedIn}: signed in`
            : '$(plug) Mainframe: not tested';
    };
    show();
    bar.show();
    mainframe.onSignInChange(show);

    // Reloads when opened, so a new deployment is there.
    const view = vscode.window.createTreeView(
        'verishift.history', { treeDataProvider: history });

    return [
        bar,
        view,
        view.onDidChangeVisibility(({ visible }) => {
            if (visible) {
                history.refresh();
            }
        }),
        vscode.commands.registerCommand(
            'verishift.refreshHistory', () => history.refresh()),
        vscode.commands.registerCommand(
            'verishift.showDeployment', async (id: number) => {
                try {
                    await documents.openDeployment(id);
                } catch (error) {
                    vscode.window.showErrorMessage(
                        `VeriShift: ${errorMessage(error)}`);
                }
            }),
        vscode.languages.registerDefinitionProvider(
            { language: 'cobol' },
            new CopybookDefinitionProvider(api.projects))
    ];
}
