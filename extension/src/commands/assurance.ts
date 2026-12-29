import * as vscode from 'vscode';
import { randomBytes } from 'node:crypto';
import {
    AssuranceAction,
    assuranceHtml,
    logLines,
    messageHtml,
    programName,
    proposalReport
} from '../views/assurancePage';
import { errorMessage } from '../api/request';
import { CommandContext } from './context';

const ACTIONS: Record<AssuranceAction, string> = {
    accept: 'verishift.accept',
    edit: 'verishift.editPython',
    reject: 'verishift.reject',
    studio: 'verishift.openInStudio',
    save: 'verishift.saveRun',
    rerun: 'verishift.rerun',
    repair: 'verishift.repair',
    versions: 'verishift.versions',
    suggest: 'verishift.suggestTests',
    trace: 'verishift.viewEvidence'
};

/** COBOL, Python and the results of one run, side by side. */
export function registerAssurance(
    context: CommandContext
): vscode.Disposable[] {
    // Its own channel, so request logging does not bury the results.
    const output = vscode.window.createOutputChannel('VeriShift Assurance');
    let panel: vscode.WebviewView | undefined;
    // The run asked for, and the run whose results are on screen. The panel's
    // buttons act only on the second.
    let shown = 0;
    let rendered = 0;
    let latest = 0;

    const render = async () => {
        const id = shown;
        const attempt = ++latest;
        const [run, view] = await Promise.all(
            [context.api.getRun(id), context.api.getEvidence(id)]);
        // Only a label; the panel works without it.
        const environment = await context.api.deployments.capabilities()
            .then((c) => c.environment ?? undefined, () => undefined);
        // A slower, older request must not replace a newer one.
        if (panel && attempt === latest) {
            panel.webview.html = assuranceHtml(
                run, view, randomBytes(16).toString('hex'), environment);
            rendered = id;
        }
        return { run, view };
    };

    const view = vscode.window.registerWebviewViewProvider(
        'verishift.assurance',
        {
            resolveWebviewView(resolved) {
                panel = resolved;
                resolved.webview.options =
                    { enableScripts: true, localResourceRoots: [] };
                resolved.webview.html =
                    '<p>Click the shield on a verification run.</p>';
                resolved.onDidDispose(() => { panel = undefined; });
                // Picks up what changed while hidden, such as a re-run.
                resolved.onDidChangeVisibility(() => void redraw());
                resolved.webview.onDidReceiveMessage(async (action) => {
                    if (rendered && Object.hasOwn(ACTIONS, action)) {
                        await vscode.commands.executeCommand(
                            ACTIONS[action as AssuranceAction], rendered);
                        await redraw();
                    }
                });
            }
        });

    /**
     * Draws again what is on screen, if anything is. If that fails, the old
     * results must not stay there looking current.
     */
    const redraw = async () => {
        if (!panel?.visible || !shown) {
            return;
        }
        try {
            await render();
        } catch (error) {
            if (panel) {
                rendered = 0;
                panel.webview.html = messageHtml(
                    `Could not load run ${shown}: ${errorMessage(error)} ` +
                    'Use the shield on the run to try again.');
            }
        }
    };
    // A finished, accepted or re-run run reloads the run list.
    const watching = context.runs.onDidChangeTreeData(() => {
        void redraw();
    });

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
        const run = await context.api.getRun(id);
        if (!run.python_source) {
            throw new Error(`Run ${id} has no Python candidate yet.`);
        }
        shown = id;
        await vscode.commands.executeCommand('vscode.setEditorLayout', {
            orientation: 0,
            groups: [{ size: 0.5 }, { size: 0.5 }]
        });
        const [cobol, python] = paths(programName(run));
        await vscode.window.showTextDocument(
            await source(cobol, run.cobol_source, `run-${id}.cbl`),
            { viewColumn: vscode.ViewColumn.One, preview: false });
        await vscode.window.showTextDocument(
            await source(python, run.python_source, `run-${id}.py`),
            { viewColumn: vscode.ViewColumn.Two, preview: false });

        // In the right-hand side bar, so it keeps the full height.
        await vscode.commands.executeCommand('verishift.assurance.focus');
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

    const suggest = context.register('verishift.suggestTests', async (item) => {
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        const answer = await context.api.getTestProposals(id);
        if (answer.proposals.length === 0) {
            vscode.window.showInformationMessage(
                `The backend has no test suggestions for run ${id}.`);
            return;
        }
        const document = await vscode.workspace.openTextDocument({
            language: 'markdown',
            content: proposalReport(id, answer)
        });
        await vscode.window.showTextDocument(
            document, { viewColumn: vscode.ViewColumn.Two });
    });

    return [output, view, watching, open, save, suggest];
}
