import * as vscode from 'vscode';
import { randomBytes } from 'node:crypto';
import {
    AssuranceAction,
    assuranceHtml,
    logLines,
    programName
} from '../views/assurancePage';
import { CommandContext } from './context';

const ACTIONS: Record<AssuranceAction, string> = {
    accept: 'verishift.accept',
    edit: 'verishift.editPython',
    reject: 'verishift.reject',
    studio: 'verishift.openInStudio',
    save: 'verishift.saveRun'
};

/** COBOL, Python and the results of one run, side by side. */
export function registerAssurance(
    context: CommandContext
): vscode.Disposable[] {
    // Its own channel, so request logging does not bury the results.
    const output = vscode.window.createOutputChannel('VeriShift Assurance');
    let panel: vscode.WebviewPanel | undefined;
    let shown = 0;

    const render = async () => {
        const [run, view] = await Promise.all(
            [context.api.getRun(shown), context.api.getEvidence(shown)]);
        // Only a label; the panel works without it.
        const environment = await context.api.deployments.capabilities()
            .then((c) => c.environment ?? undefined, () => undefined);
        if (panel) {
            panel.webview.html = assuranceHtml(
                run, view, randomBytes(16).toString('hex'), environment);
        }
        return { run, view };
    };

    const paths = (name: string) => [
        `original/cobol/${name}.cbl`,
        `modernized/python/${name.toLowerCase()}.py`
    ];

    /** The saved copy if it still matches, else the read-only run document. */
    const source = async (path: string, text: string, fallback: string) => {
        const folder = vscode.workspace.workspaceFolders?.[0];
        if (folder) {
            const uri = vscode.Uri.joinPath(folder.uri, path);
            try {
                const bytes = await vscode.workspace.fs.readFile(uri);
                if (new TextDecoder().decode(bytes) === text) {
                    return uri;
                }
            } catch {
                // Not saved yet.
            }
        }
        return vscode.Uri.from({ scheme: 'verishift', path: `/${fallback}` });
    };

    const open = context.register('verishift.openWorkbench', async (item) => {
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        shown = id;
        const run = await context.api.getRun(id);
        if (!run.python_source) {
            throw new Error(`Run ${id} has no Python candidate yet.`);
        }
        await vscode.commands.executeCommand('vscode.setEditorLayout', {
            orientation: 0,
            groups: [{ size: 0.4 }, { size: 0.34 }, { size: 0.26 }]
        });
        const [cobol, python] = paths(programName(run));
        await vscode.window.showTextDocument(
            await source(cobol, run.cobol_source, `run-${id}.cbl`),
            { viewColumn: vscode.ViewColumn.One, preview: false });
        await vscode.window.showTextDocument(
            await source(python, run.python_source, `run-${id}.py`),
            { viewColumn: vscode.ViewColumn.Two, preview: false });

        if (!panel) {
            panel = vscode.window.createWebviewPanel(
                'verishift.assurance', 'VeriShift Assurance',
                vscode.ViewColumn.Three,
                { enableScripts: true, localResourceRoots: [] });
            panel.onDidDispose(() => { panel = undefined; });
            panel.webview.onDidReceiveMessage(async (action) => {
                if (Object.hasOwn(ACTIONS, action)) {
                    await vscode.commands.executeCommand(
                        ACTIONS[action as AssuranceAction], shown);
                    await render();
                }
            });
        }
        const { view } = await render();
        output.clear();
        logLines(run, view).forEach((line) => output.appendLine(line));
        output.show(true);
    });

    const save = context.register('verishift.saveRun', async (item) => {
        const id = await context.pickRunId(item);
        const folder = vscode.workspace.workspaceFolders?.[0];
        if (id === undefined) {
            return;
        }
        if (!folder) {
            throw new Error('Open a folder first.');
        }
        const [run, view] = await Promise.all(
            [context.api.getRun(id), context.api.getEvidence(id)]);
        const [cobol, python] = paths(programName(run));
        const files: [string, string][] = [
            [cobol, run.cobol_source],
            [python, run.python_source ?? ''],
            ['tests/test_cases.json', JSON.stringify(run.test_cases, null, 2)],
            ['evidence/verification.json', JSON.stringify(view, null, 2)]
        ];
        if (await vscode.window.showWarningMessage(
            `Save run ${id} into ${folder.name}?`,
            {
                modal: true,
                detail: 'These files are written, replacing any with the ' +
                    'same name:\n' + files.map(([path]) => path).join('\n')
            },
            'Save'
        ) !== 'Save') {
            return;
        }
        for (const [path, text] of files) {
            await vscode.workspace.fs.writeFile(
                vscode.Uri.joinPath(folder.uri, path),
                new TextEncoder().encode(text));
        }
        vscode.window.showInformationMessage(
            `Saved ${files.length} files of run ${id}.`);
    });

    return [output, open, save];
}
