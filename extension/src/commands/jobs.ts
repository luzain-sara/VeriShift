import * as path from 'node:path';
import { existsSync, readFileSync } from 'node:fs';
import { mkdir } from 'node:fs/promises';
import { randomBytes } from 'node:crypto';
import * as vscode from 'vscode';
import { errorMessage } from '../api/request';
import { extract, fromFolder, fromMainframe } from '../services/discovery';
import { Resource, buildGraph } from '../services/jobGraph';
import {
    runFailure, runReport, storedCandidate, submit, uploadFiles, waitForRun
} from '../services/workflow';
import { jobGraphHtml } from '../views/jobGraphPage';
import { CommandContext } from './context';
import { chooseMembers } from './pickMembers';

export function registerJobs(context: CommandContext): vscode.Disposable {
    let output: vscode.OutputChannel | undefined;
    // Shared, so two graph tabs cannot run at the same time.
    let busy = false;
    return context.register('verishift.discoverJobs', async () => {
        const local = 'A folder on this computer';
        const choice = await vscode.window.showQuickPick(
            [
                { label: local, detail: 'Read .jcl, .cbl and .cpy files' },
                { label: 'The mainframe', detail: 'Choose JCL, COBOL and copybook members; read through the backend' }
            ],
            { title: 'Discover JCL jobs', ignoreFocusOut: true });
        if (!choice) {
            return;
        }
        let resources: Resource[];
        let origin: string;
        let warnings: string[] = [];
        let root: string | undefined;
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
            root = folder.fsPath;
            origin = `local folder "${path.basename(folder.fsPath)}" (not read from a mainframe)`;
        } else {
            const selection = await chooseMembers(context.api.projects);
            if (!selection) {
                return;
            }
            const found = await vscode.window.withProgress(
                {
                    location: vscode.ProgressLocation.Notification,
                    title: 'VeriShift: reading the mainframe',
                    cancellable: true
                },
                (progress, token) => fromMainframe(context.api.projects,
                    (message) => progress.report({ message }),
                    () => token.isCancellationRequested,
                    selection.members));
            resources = found.resources;
            warnings = [...selection.warnings, ...found.warnings];
            if (resources.length === 0) {
                throw new Error('None of the chosen members could be read. ' + warnings.join(' '));
            }
            const status = await context.api.projects.mainframeStatus();
            origin = `mainframe ${status.host ?? '(unnamed)'} through ${context.api.baseUrl}`;
        }
        const graph = buildGraph(resources);
        const scenarios = root ? readScenarios(root) : [];
        output ??= vscode.window.createOutputChannel('VeriShift Workflow');
        graph.unresolved.push(...warnings);

        const panel = vscode.window.createWebviewPanel(
            'verishift.jobGraph', 'Job Dependency Graph',
            vscode.ViewColumn.One, { enableScripts: true, retainContextWhenHidden: true });
        panel.webview.html = jobGraphHtml(
            graph, origin, randomBytes(16).toString('hex'));
        panel.webview.onDidReceiveMessage(async (message) => {
            if (message.action && busy) {
                vscode.window.showInformationMessage('VeriShift: still working on the last request.');
                return;
            }
            try {
                busy ||= !!message.action;
                if (message.action === 'extract') {
                    await save(graph, resources, origin);
                    return;
                }
                if (message.action) {
                    await execute(context, output!, message.action,
                        uploadFiles(graph, resources, origin), scenarios);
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
            } finally {
                if (message.action) {
                    busy = false;
                }
            }
        });
    });
}

interface Scenario {
    id: string;
    datasets: { [dsn: string]: string };
}

function readScenarios(root: string): Scenario[] {
    const file = path.join(root, 'scenarios.json');
    if (!existsSync(file)) {
        return [];
    }
    try {
        const found = JSON.parse(readFileSync(file, 'utf8')) as Scenario[];
        if (Array.isArray(found) && found.every((item) => item?.id && item.datasets)) {
            return found;
        }
    } catch {
        // Reported below.
    }
    vscode.window.showWarningMessage(
        'VeriShift: scenarios.json is not a list of {id, datasets}, so it is ignored.');
    return [];
}

/** Uploads the application, then runs it as the backend parsed it. */
async function execute(
    context: CommandContext,
    output: vscode.OutputChannel,
    action: 'run' | 'modernize' | 'preview',
    files: ReturnType<typeof uploadFiles>,
    scenarios: Scenario[]
): Promise<void> {
    let inputs: Scenario['datasets'] | undefined;
    let scenarioId: string | undefined;
    if (scenarios.length) {
        const picked = await vscode.window.showQuickPick(
            scenarios.map((item) => ({ label: item.id, inputs: item.datasets })),
            { title: 'Which input scenario?', ignoreFocusOut: true });
        if (!picked) {
            return;
        }
        inputs = picked.inputs;
        scenarioId = picked.label;
    }
    const confirmed = await vscode.window.showWarningMessage(
        `Upload ${files.length} files to ${context.api.baseUrl} and run them?`,
        {
            modal: true,
            detail: action === 'modernize'
                ? 'The backend sends the COBOL to its AI model (Gemini), then runs the Python in its sandbox.'
                : 'They run in the backend sandbox, not on a mainframe.'
        },
        'Run'
    );
    if (confirmed !== 'Run') {
        return;
    }
    const api = context.api.projects;
    await vscode.window.withProgress(
        {
            location: vscode.ProgressLocation.Notification,
            title: 'VeriShift workflow',
            cancellable: true
        },
        async (progress, token) => {
            progress.report({ message: 'uploading' });
            const jobs = files.filter((item) => item.path.startsWith('jcl/'))
                .map((item) => path.parse(item.path).name).join(' ');
            const { projectId, snapshotId } =
                await submit(api, `${jobs} (workflow from VS Code)`.slice(0, 200), files);
            const datasets = inputs ? { datasets: inputs } : {};
            let id: number;
            // Both sides carry the same scenario and candidate, so a
            // backend can compare them.
            const scenario = scenarioId ? { scenario_id: scenarioId } : {};
            if (action === 'run') {
                const made = storedCandidate(
                    await api.workflowRuns(projectId), snapshotId);
                id = await api.createWorkflowRun({
                    project_id: projectId, snapshot_id: snapshotId,
                    side: 'cobol', ...datasets, ...scenario,
                    ...(made ? { candidate_run_id: made.id } : {})
                });
            } else if (action === 'modernize') {
                id = await api.modernizeWorkflow(projectId, {
                    snapshot_id: snapshotId,
                    ...datasets,
                    ...scenario
                });
            } else {
                // Only Python made from exactly these files.
                const earlier = storedCandidate(
                    await api.workflowRuns(projectId), snapshotId);
                if (!earlier) {
                    throw new Error(
                        'There is no modernized Python for these files yet. ' +
                        'Use "Modernize with Gemini" first. Nothing was run.');
                }
                id = await api.createWorkflowRun({
                    project_id: projectId, side: 'python',
                    candidate_run_id: earlier.id, ...datasets, ...scenario
                });
            }
            const run = await waitForRun(api, id,
                (state) => progress.report({
                    message: `${state.stage ?? state.status}, ` +
                        `${state.progress.done}/${state.progress.total} steps`
                }),
                () => token.isCancellationRequested);
            output.appendLine(runReport(run));
            output.show(true);
            const failure = runFailure(run);
            if (failure) {
                // Not awaited: the progress notification must close.
                vscode.window.showWarningMessage(`VeriShift: ${failure}`);
            }
            if (run.side === 'python') {
                for (const program of Object.keys(run.modules ?? {})) {
                    await context.documents.openWorkflowPython(run.id, program);
                }
            }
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
