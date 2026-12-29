import * as vscode from 'vscode';
import { VeriShiftApiClient } from './api/client';
import { errorMessage } from './api/request';
import { registerConnection, tokenKey } from './commands/connection';
import { CommandContext } from './commands/context';
import {
    registerModernize,
    registerModernizeModule
} from './commands/modernize';
import { registerDeployment } from './commands/deployment';
import { ProgramPairs, registerPair } from './commands/pair';
import { registerImport } from './commands/importCobol';
import { registerLocal } from './commands/local';
import { registerMainframe } from './commands/mainframe';
import { registerProjects } from './commands/projects';
import { registerRepair } from './commands/repair';
import { registerReview } from './commands/review';
import { registerJobs } from './commands/jobs';
import { registerAssurance } from './commands/assurance';
import { registerWorkbench } from './commands/workbench';
import { MainframeViews } from './views/MainframeProvider';
import { ProjectsProvider } from './views/ProjectsProvider';
import { RunPage } from './views/runDetails';
import { RunSourceProvider } from './views/RunSourceProvider';
import { VerificationRunsProvider } from './views/VerificationRunsProvider';

export function activate(context: vscode.ExtensionContext): void {
    const output = vscode.window.createOutputChannel(
        'VeriShift', { log: true });
    const apiClient = new VeriShiftApiClient(
        (baseUrl) => context.secrets.get(tokenKey(baseUrl)),
        (line, failed) => failed ? output.error(line) : output.info(line));
    const runsProvider = new VerificationRunsProvider(apiClient);
    const documents = new RunSourceProvider(apiClient);
    const commands = new CommandContext(
        apiClient, runsProvider, documents, context.globalState);

    const pairs = new ProgramPairs(commands, context.workspaceState);

    const projects = new ProjectsProvider(apiClient.projects);

    const mainframe = new MainframeViews(
        apiClient.projects, apiClient.deployments);

    const helloCommand = vscode.commands.registerCommand(
        'verishift.helloWorld',
        () => {
            vscode.window.showInformationMessage(
                'VeriShift Connect is ready!'
            );
        }
    );

    const checkBackendCommand = vscode.commands.registerCommand(
        'verishift.checkBackend',
        async () => {
            try {
                const health = await apiClient.getHealth() as
                    { docker?: { available?: boolean } } | null;
                vscode.window.showInformationMessage(
                    `VeriShift backend is connected (${apiClient.baseUrl}). ` +
                    (health?.docker?.available
                        ? 'Docker is available.'
                        : 'Docker is not available, so it cannot run programs.')
                );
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
                documents.refreshOpenDocuments();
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

    // Used by the rows under a run. It needs arguments, so it is not listed
    // in package.json and does not appear in the Command Palette.
    const openPageCommand = commands.register(
        'verishift.openRunPage',
        (runId: number, page: RunPage) => documents.open(runId, page)
    );

    const openPickedRun = (name: string, page: RunPage) =>
        commands.register(name, async (item) => {
            const id = await commands.pickRunId(item);
            if (id !== undefined) {
                await documents.open(id, page);
            }
        });

    context.subscriptions.push(
        output,
        ...registerAssurance(commands),
        registerImport(commands),
        ...registerLocal(commands,
            vscode.Uri.joinPath(context.globalStorageUri, 'build').fsPath,
            context.workspaceState),
        ...registerWorkbench(apiClient, mainframe, documents),
        helloCommand,
        checkBackendCommand,
        refreshRunsCommand,
        openPageCommand,
        openPickedRun('verishift.compare', 'compare'),
        openPickedRun('verishift.viewEvidence', 'evidence'),
        registerModernize(commands, pairs),
        ...registerPair(commands, pairs),
        registerModernizeModule(commands, pairs),
        registerJobs(commands),
        ...registerProjects(commands, projects, pairs),
        ...registerMainframe(commands, projects, mainframe),
        ...registerDeployment(commands, mainframe),
        vscode.window.createTreeView(
            'verishift.datasets', { treeDataProvider: mainframe.datasets }),
        vscode.window.createTreeView(
            'verishift.uss', { treeDataProvider: mainframe.uss }),
        vscode.window.createTreeView(
            'verishift.jobs', { treeDataProvider: mainframe.jobs }),
        vscode.commands.registerCommand(
            'verishift.refreshMainframe', () => mainframe.refresh()),
        vscode.window.createTreeView(
            'verishift.projects', { treeDataProvider: projects }),
        ...registerReview(commands, context.workspaceState),
        ...registerRepair(commands),
        // A different backend has different runs, projects and mainframe.
        vscode.workspace.onDidChangeConfiguration((event) => {
            if (event.affectsConfiguration('verishift.apiBaseUrl')) {
                void runsProvider.refresh();
                projects.refresh();
                mainframe.refresh();
            }
        }),
        ...registerConnection(commands, context.secrets),
        vscode.workspace.registerTextDocumentContentProvider(
            RunSourceProvider.scheme, documents),
        vscode.window.createTreeView(
            'verishift.runs', { treeDataProvider: runsProvider })
    );
}

export function deactivate(): void {}
