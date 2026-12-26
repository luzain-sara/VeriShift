import * as vscode from 'vscode';
import { VeriShiftApiClient } from '../api/client';
import { SourceKind } from './runDetails';

const EXTENSIONS: Record<SourceKind, string> = { cobol: 'cbl', python: 'py' };

/**
 * Serves a run's source as a read-only document. VS Code asks for the text
 * whenever a URI such as verishift:/run-7.py is opened.
 */
export class RunSourceProvider implements vscode.TextDocumentContentProvider {
    static readonly scheme = 'verishift';

    private readonly changed = new vscode.EventEmitter<vscode.Uri>();
    readonly onDidChange = this.changed.event;

    constructor(private readonly apiClient: VeriShiftApiClient) {}

    async provideTextDocumentContent(uri: vscode.Uri): Promise<string> {
        const match = /^\/run-(\d+)\.(cbl|py)$/.exec(uri.path);
        if (!match) {
            throw new Error(`Unknown VeriShift document: ${uri.path}`);
        }

        const run = await this.apiClient.getRun(Number(match[1]));
        const source =
            match[2] === 'cbl' ? run.cobol_source : run.python_source;
        if (!source) {
            throw new Error(`Run ${run.id} has no Python candidate yet.`);
        }
        return source;
    }

    async open(runId: number, kind: SourceKind): Promise<void> {
        const uri = vscode.Uri.from({
            scheme: RunSourceProvider.scheme,
            path: `/run-${runId}.${EXTENSIONS[kind]}`
        });
        const document = await vscode.workspace.openTextDocument(uri);
        await vscode.window.showTextDocument(document);
    }

    /** Reloads the documents that are open, after the runs were refreshed. */
    refreshOpenDocuments(): void {
        for (const document of vscode.workspace.textDocuments) {
            if (document.uri.scheme === RunSourceProvider.scheme) {
                this.changed.fire(document.uri);
            }
        }
    }
}
