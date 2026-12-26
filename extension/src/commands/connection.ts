import * as vscode from 'vscode';
import { CommandContext } from './context';

/** Tokens are stored per address, so one is never sent to another server. */
export function tokenKey(baseUrl: string): string {
    return `token:${baseUrl}`;
}

export function registerConnection(
    context: CommandContext,
    secrets: vscode.SecretStorage
): vscode.Disposable[] {
    const setToken = context.register('verishift.setToken', async () => {
        const baseUrl = context.api.baseUrl;
        const token = await vscode.window.showInputBox({
            title: 'VeriShift access token',
            prompt: `For ${baseUrl}. Leave empty to remove the stored token.`,
            password: true,
            ignoreFocusOut: true
        });
        if (token === undefined) {
            return;
        }
        if (token.trim()) {
            await secrets.store(tokenKey(baseUrl), token.trim());
        } else {
            await secrets.delete(tokenKey(baseUrl));
        }
        await context.refresh();
        vscode.window.showInformationMessage(
            token.trim() ? 'Access token stored.' : 'Access token removed.');
    });

    const studio = context.register('verishift.openInStudio', async (item) => {
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        const base = vscode.workspace.getConfiguration('verishift')
            .get<string>('studioUrl', 'http://localhost:5173')
            .replace(/\/+$/, '');
        if (!/^https?:\/\//i.test(base)) {
            throw new Error('Check the verishift.studioUrl setting.');
        }
        // A string keeps "#/runs/7" as it is; a Uri would encode the slashes.
        await vscode.commands.executeCommand(
            'vscode.open', `${base}/#/runs/${id}`);
    });

    return [setToken, studio];
}
