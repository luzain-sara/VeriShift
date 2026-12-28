import * as vscode from 'vscode';
import { VeriShiftApiClient } from '../api/client';
import { deploymentText, jobText } from '../services/deploymentReport';
import { evidenceMarkdown } from './evidenceReport';
import { RunPage } from './runDetails';

/**
 * Serves a run's sources and evidence as read-only documents. VS Code asks for
 * the text whenever a URI such as verishift:/run-7.py is opened.
 */
export class RunSourceProvider implements vscode.TextDocumentContentProvider {
    static readonly scheme = 'verishift';

    private readonly changed = new vscode.EventEmitter<vscode.Uri>();
    readonly onDidChange = this.changed.event;

    constructor(private readonly apiClient: VeriShiftApiClient) {}

    async provideTextDocumentContent(uri: vscode.Uri): Promise<string> {
        const member = /^\/member\/([^/]+)\/([^/.]+)\.(?:cbl|cpy|jcl)$/.exec(uri.path);
        if (member) {
            return this.apiClient.projects.member(member[1], member[2]);
        }
        if (uri.path.startsWith('/uss/')) {
            return this.apiClient.projects.ussFile(uri.path.slice('/uss'.length));
        }

        // Why a program has no Python yet.
        if (uri.path.startsWith('/note/')) {
            return uri.query;
        }
        // Read-only, so a preview never leaves unsaved files behind.
        const module = /^\/workflow\/(\d+)\/([^/]+)\.py$/.exec(uri.path);
        if (module) {
            const run = await this.apiClient.projects.workflowRun(Number(module[1]));
            const source = run.modules?.[module[2]];
            if (!source) {
                throw new Error(`Workflow run ${run.id} has no Python for ${module[2]}.`);
            }
            return source;
        }

        // Named after the program, so the tab says loanint.py.
        const candidate = /^\/candidate\/(\d+)\/[^/]+\.py$/.exec(uri.path);
        if (candidate) {
            const run = await this.apiClient.getRun(Number(candidate[1]));
            if (!run.python_source) {
                throw new Error(`Run ${run.id} has no Python candidate yet.`);
            }
            return run.python_source;
        }

        const file = /^\/project\/(\d+)\/(\d+)\/(.+)$/.exec(uri.path);
        if (file) {
            return this.apiClient.projects.file(
                Number(file[1]), Number(file[2]), file[3]);
        }

        const record = /^\/(deployment|job)-(\d+)\.txt$/.exec(uri.path);
        if (record) {
            const { deployments } = this.apiClient;
            return record[1] === 'job'
                ? jobText(await deployments.job(Number(record[2])))
                : deploymentText(await deployments.get(Number(record[2])));
        }

        const spool = /^\/spool-(\d+)-(\d+)\.txt$/.exec(uri.path);
        if (spool) {
            const job = await this.apiClient.deployments.job(Number(spool[1]));
            const output = job.spool[Number(spool[2])];
            if (!output) {
                throw new Error(`Job ${job.id} has no such output file.`);
            }
            return output.truncated
                ? `${output.content}\n(cut off by the backend)\n`
                : output.content;
        }

        const match = /^\/run-(\d+)(\.cbl|\.py|-evidence\.md)$/.exec(uri.path);
        if (!match) {
            throw new Error(`Unknown VeriShift document: ${uri.path}`);
        }
        const id = Number(match[1]);

        if (match[2] === '-evidence.md') {
            return evidenceMarkdown(...await Promise.all([
                this.apiClient.getRun(id),
                this.apiClient.getEvidence(id),
                this.apiClient.getReviews(id),
                this.apiClient.getExtractedRules(id)
            ]));
        }

        const run = await this.apiClient.getRun(id);
        const source =
            match[2] === '.cbl' ? run.cobol_source : run.python_source;
        if (!source) {
            throw new Error(`Run ${id} has no Python candidate yet.`);
        }
        return source;
    }

    async open(runId: number, page: RunPage): Promise<void> {
        const cobol = this.uri(`run-${runId}.cbl`);
        const python = this.uri(`run-${runId}.py`);

        if (page === 'compare') {
            // Load first, so a problem is reported instead of an empty diff.
            await this.load(cobol);
            await this.load(python);
            await vscode.commands.executeCommand(
                'vscode.diff',
                cobol,
                python,
                `Run ${runId}: COBOL ↔ Python`
            );
        } else if (page === 'evidence') {
            const evidence = this.uri(`run-${runId}-evidence.md`);
            await this.load(evidence);
            await vscode.commands.executeCommand(
                'markdown.showPreview',
                evidence
            );
        } else {
            await vscode.window.showTextDocument(
                await this.load(page === 'cobol' ? cobol : python));
        }
    }

    async openDeployment(id: number): Promise<void> {
        await vscode.window.showTextDocument(
            await this.load(this.uri(`deployment-${id}.txt`)));
    }

    async openJob(id: number): Promise<void> {
        await vscode.window.showTextDocument(
            await this.load(this.uri(`job-${id}.txt`)));
    }

    async openSpool(jobId: number, index: number): Promise<void> {
        await vscode.window.showTextDocument(
            await this.load(this.uri(`spool-${jobId}-${index}.txt`)));
    }

    /** Reads the member from the mainframe; nothing is stored. */
    async openMember(
        dataset: string,
        member: string,
        suffix: '.cbl' | '.cpy' | '.jcl'
    ): Promise<void> {
        await vscode.window.showTextDocument(await this.load(
            this.uri(`member/${dataset}/${member}${suffix}`)));
    }

    /** One program's Python from a workflow run, beside the job graph. */
    async openWorkflowPython(runId: number, program: string): Promise<void> {
        await vscode.window.showTextDocument(
            await this.load(this.uri(`workflow/${runId}/${program}.py`)),
            { viewColumn: vscode.ViewColumn.Two, preview: false });
    }

    async openUssFile(path: string): Promise<void> {
        await vscode.window.showTextDocument(
            await this.load(this.uri(`uss${path}`)));
    }

    async openProjectFile(
        projectId: number,
        snapshotId: number,
        path: string
    ): Promise<void> {
        await vscode.window.showTextDocument(await this.load(
            this.uri(`project/${projectId}/${snapshotId}/${path}`)));
    }

    /** Reloads the documents that are open, after something changed. */
    refreshOpenDocuments(): void {
        for (const document of vscode.workspace.textDocuments) {
            if (document.uri.scheme === RunSourceProvider.scheme) {
                this.changed.fire(document.uri);
            }
        }
    }

    private load(uri: vscode.Uri): Thenable<vscode.TextDocument> {
        // Also updates a document that VS Code still holds from earlier.
        this.changed.fire(uri);
        return vscode.workspace.openTextDocument(uri);
    }

    private uri(name: string): vscode.Uri {
        return vscode.Uri.from({
            scheme: RunSourceProvider.scheme,
            path: `/${name}`
        });
    }
}
