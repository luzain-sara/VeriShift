import * as vscode from 'vscode';

/** Side by side documents that are read only, so a comparison never asks to be saved. */
export function readOnlyDiff(scheme: string, fileName: string) {
    const shown = new Map<string, string>();
    const provider = vscode.workspace.registerTextDocumentContentProvider(scheme, {
        provideTextDocumentContent: (uri) => shown.get(uri.path) ?? ''
    });
    const readOnly = (content: string) => {
        const path = `/${shown.size + 1}/${fileName}`;
        shown.set(path, content);
        return vscode.Uri.from({ scheme, path });
    };
    const show = async (left: string, right: string, title: string) => {
        await vscode.commands.executeCommand(
            'vscode.diff', readOnly(left), readOnly(right), title);
    };
    return { provider, show };
}
