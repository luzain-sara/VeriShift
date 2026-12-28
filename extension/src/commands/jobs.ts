import * as path from 'node:path';
import { existsSync } from 'node:fs';
import { mkdir } from 'node:fs/promises';
import { randomBytes } from 'node:crypto';
import * as vscode from 'vscode';
import { errorMessage } from '../api/request';
import { extract, fromFolder, fromMainframe } from '../services/discovery';
import { Resource, buildGraph } from '../services/jobGraph';
import { jobGraphHtml } from '../views/jobGraphPage';
import { CommandContext } from './context';

export function registerJobs(context: CommandContext): vscode.Disposable {
    return context.register('verishift.discoverJobs', async () => {
        const local = 'A folder on this computer';
        const choice = await vscode.window.showQuickPick(
            [
                { label: local, detail: 'Read .jcl, .cbl and .cpy files' },
                { label: 'The mainframe', detail: 'Read JCL, COBOL and copybook datasets through the backend' }
            ],
            { title: 'Discover JCL jobs', ignoreFocusOut: true });
        if (!choice) {
            return;
        }
        let resources: Resource[];
        let origin: string;
        let warnings: string[] = [];
        if (choice.label === local) {
            const [folder] = await vscode.window.showOpenDialog({
                title: 'Folder with the application',
                canSelectFolders: true,
                canSelectFiles: false,
                defaultUri: vscode.workspace.workspaceFolders?.[0]?.uri
            }) ?? [];
            if (!folder) {
                return;
            }
            resources = fromFolder(folder.fsPath);
            origin = `local folder "${path.basename(folder.fsPath)}" (not read from a mainframe)`;
        } else {
            const found = await vscode.window.withProgress(
                {
                    location: vscode.ProgressLocation.Notification,
                    title: 'VeriShift: reading the mainframe',
                    cancellable: true
                },
                (progress, token) => fromMainframe(context.api.projects,
                    (message) => progress.report({ message }),
                    () => token.isCancellationRequested));
            ({ resources, warnings } = found);
            const status = await context.api.projects.mainframeStatus();
            origin = `mainframe ${status.host ?? '(unnamed)'} through ${context.api.baseUrl}`;
        }
        const graph = buildGraph(resources);
        graph.unresolved.push(...warnings);

        const panel = vscode.window.createWebviewPanel(
            'verishift.jobGraph', 'Job Dependency Graph',
            vscode.ViewColumn.One, { enableScripts: true, retainContextWhenHidden: true });
        panel.webview.html = jobGraphHtml(
            graph, origin, randomBytes(16).toString('hex'));
        panel.webview.onDidReceiveMessage(async (message) => {
            try {
                if (message.extract) {
                    await save(graph, resources, origin);
                    return;
                }
                // Only what was discovered can be opened.
                const resource = resources.find((item) => item.location === message.open);
                if (!resource) {
                    return;
                }
                const member = /^(.+)\((.+)\)$/.exec(resource.location);
                if (member && !path.isAbsolute(resource.location) && resource.kind !== 'data') {
                    const suffix = { jcl: '.jcl', cobol: '.cbl', copybook: '.cpy', data: '.txt' } as const;
                    await context.documents.openMember(
                        member[1], member[2], suffix[resource.kind]);
                    return;
                }
                await vscode.window.showTextDocument(
                    vscode.Uri.file(resource.location), { viewColumn: vscode.ViewColumn.Two });
            } catch (error) {
                vscode.window.showErrorMessage(`VeriShift: ${errorMessage(error)}`);
            }
        });
    });
}

async function save(
    graph: ReturnType<typeof buildGraph>,
    resources: Resource[],
    origin: string
): Promise<void> {
    const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
    if (!root) {
        throw new Error('Open a folder first.');
    }
    const parent = path.join(root, 'modernization');
    let target = path.join(parent, 'jobs');
    for (let n = 2; existsSync(target); n++) {
        target = path.join(parent, `jobs-${n}`);
    }
    await mkdir(parent, { recursive: true });
    const count = await extract(target, graph, resources, origin);
    vscode.window.showInformationMessage(
        `Extracted ${count} files and manifest.json to ${path.relative(root, target)}.`);
}
