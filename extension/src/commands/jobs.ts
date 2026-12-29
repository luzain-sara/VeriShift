import * as path from 'node:path';
import { existsSync, readFileSync } from 'node:fs';
import { mkdir } from 'node:fs/promises';
import { randomBytes } from 'node:crypto';
import * as vscode from 'vscode';
import { errorMessage } from '../api/request';
import { refusal } from '../services/workflowReview';
import { extract, fromFolder, fromMainframe } from '../services/discovery';
import { Resource, buildGraph } from '../services/jobGraph';
import {
    missingInputs, runFailure, runReport, scenarioFields, storedCandidate, submit, uploadFiles,
    waitForRun
} from '../services/workflow';
import { Scenario } from '../models/workflow';
import { jobGraphHtml } from '../views/jobGraphPage';
import { readOnlyDiff } from '../views/readOnlyDiff';
import { CommandContext } from './context';
import { chooseMembers } from './pickMembers';
import {
    Drafts, Review, allowPreview, approvalLine, candidates, compare
} from './workflowReview';

// How long between looks for a repair whose answer was lost.
const LOST_POLL_MS = 5000;

export function registerJobs(
    context: CommandContext, pollMs = LOST_POLL_MS
): vscode.Disposable {
    const diff = readOnlyDiff('verishift-workflow', 'workflow.txt');
    let output: vscode.OutputChannel | undefined;
    const drafts: Drafts = new Map();
    // Shared, so two graph tabs cannot run at the same time.
    let busy = false;
    const command = context.register('verishift.discoverJobs', async () => {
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
                if (message.action === 'compare' || message.action === 'candidates') {
                    const review = await open(context, output!, { diff, pollMs, drafts },
                        uploadFiles(graph, resources, origin, declared(root)));
                    if (review) {
                        await (message.action === 'compare'
                            ? compare(review) : candidates(review, scenarios));
                    }
                    return;
                }
                if (message.action) {
                    await execute(context, output!, message.action,
                        uploadFiles(graph, resources, origin, declared(root)), scenarios);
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
                // A bare 404 means a missing route only for the workflow actions.
                const review = ['compare', 'candidates'].includes(message.action);
                vscode.window.showErrorMessage(
                    `VeriShift: ${review ? refusal(error) : errorMessage(error)}`);
            } finally {
                if (message.action) {
                    busy = false;
                }
            }
        });
    });
    return vscode.Disposable.from(command, diff.provider);
}

/** Finds these files' project on the backend, to look at its runs. */
async function open(
    context: CommandContext,
    output: vscode.OutputChannel,
    shared: Pick<Review, 'diff' | 'pollMs' | 'drafts'>,
    files: ReturnType<typeof uploadFiles>
): Promise<Review | undefined> {
    const confirmed = await vscode.window.showWarningMessage(
        `Upload ${files.length} files to ${context.api.baseUrl} to find their workflow runs?`,
        { modal: true, detail: 'Nothing is run by this step.' },
        'Upload');
    if (confirmed !== 'Upload') {
        return undefined;
    }
    const api = context.api.projects;
    const { projectId, snapshotId } = await submit(api, projectName(files), files);
    return {
        api, output, projectId, snapshotId, ...shared,
        askName: () => context.askReviewer()
    };
}

const projectName = (files: ReturnType<typeof uploadFiles>) => {
    const jobs = files.filter((item) => item.path.startsWith('jcl/'))
        .map((item) => path.parse(item.path).name).join(' ');
    return `${jobs} (workflow from VS Code)`.slice(0, 200);
};

/** The text of the folder's scenarios.json, to upload so the backend requires its inputs. */
function declared(root: string | undefined): string | undefined {
    const file = root && path.join(root, 'scenarios.json');
    return file && existsSync(file) ? readFileSync(file, 'utf8') : undefined;
}

function readScenarios(root: string): Scenario[] {
    const file = path.join(root, 'scenarios.json');
    if (!existsSync(file)) {
        return [];
    }
    try {
        const found = JSON.parse(readFileSync(file, 'utf8')) as Scenario[];
        if (Array.isArray(found) && found.every((item) => item?.id && item.datasets &&
            (item.absent === undefined || Array.isArray(item.absent)))) {
            return found;
        }
    } catch {
        // Reported below.
    }
    vscode.window.showWarningMessage(
        'VeriShift: scenarios.json is not a list of {id, datasets, absent}, so it is ignored.');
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
    let chosen: Scenario | undefined;
    if (scenarios.length) {
        const picked = await vscode.window.showQuickPick(
            scenarios.map((item) =>
                ({ label: item.id, description: missingInputs(item), item })),
            { title: 'Which input scenario?', ignoreFocusOut: true });
        if (!picked) {
            return;
        }
        chosen = picked.item;
    }
    // The modernize route cannot withhold an input; the default data would be used instead.
    if (action === 'modernize' && chosen?.absent?.length) {
        throw new Error('"Modernize with Gemini" cannot run with an input absent. Modernize ' +
            'with another scenario, then use Preview and Run for this one. Nothing was sent.');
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
            const { projectId, snapshotId } =
                await submit(api, projectName(files), files);
            // Both sides carry the same scenario and candidate, so a
            // backend can compare them.
            const inputs = chosen ? scenarioFields(chosen) : {};
            let id: number;
            if (action === 'run') {
                const made = storedCandidate(
                    await api.workflowRuns(projectId), snapshotId);
                id = await api.createWorkflowRun({
                    project_id: projectId, snapshot_id: snapshotId,
                    side: 'cobol', ...inputs,
                    ...(made ? { candidate_run_id: made.id } : {})
                });
            } else if (action === 'modernize') {
                id = await api.modernizeWorkflow(projectId, {
                    snapshot_id: snapshotId,
                    ...inputs
                });
            } else {
                // Only Python made from exactly these files.
                const runs = await api.workflowRuns(projectId);
                const earlier = storedCandidate(runs, snapshotId);
                if (!earlier) {
                    throw new Error(
                        'There is no modernized Python for these files yet. ' +
                        'Use "Modernize with Gemini" first. Nothing was run.');
                }
                // The newest candidate may be a repair nobody has verified.
                if (!await allowPreview(api, output, runs, earlier)) {
                    return;
                }
                id = await api.createWorkflowRun({
                    project_id: projectId, side: 'python',
                    candidate_run_id: earlier.id, ...inputs
                });
            }
            const run = await waitForRun(api, id,
                (state) => progress.report({
                    message: `${state.stage ?? state.status}, ` +
                        `${state.progress.done}/${state.progress.total} steps`
                }),
                () => token.isCancellationRequested);
            output.appendLine(runReport(run));
            if (action === 'preview') {
                // Read again: the new run can cancel an acceptance.
                output.appendLine(await approvalLine(api, run.id));
            }
            output.show(true);
            const failure = runFailure(run, !!chosen?.absent?.length);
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
