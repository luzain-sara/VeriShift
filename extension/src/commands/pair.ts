// A COBOL program on the left and the Python made from it on the right.
import * as vscode from 'vscode';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import * as path from 'node:path';
import { ApiError, errorMessage } from '../api/request';
import { VerificationRun } from '../models/run';
import { candidateSha } from '../services/candidate';
import { inspectProgram } from '../services/importCobol';
import { ProjectFileItem } from '../views/ProjectsProvider';
import { CommandContext } from './context';
import { createLocalRun } from './modernize';

const PAIRS_KEY = 'programRuns';
const COBOL = /\.(cbl|cob|cobol)$/i;

/** Which run was made from a file, and from which version of it. */
interface Link {
    runId: number;
    /** A restarted backend can give the same number to another run. */
    createdAt: string;
    fingerprint: string;
}

/** A program in a backend project, as listed in the Projects view. */
export interface ProjectProgram {
    projectId: number;
    snapshotId: number;
    path: string;
}

type Candidate =
    { run: VerificationRun; python: string } | { reason: string };

const NOT_YET = 'This program has not been modernized yet.';
const GENERATION_LIMIT_MS = 10 * 60_000;

const lensKey = (uri: vscode.Uri) => `${uri.path}?${uri.query}`;

/** The program and every copybook it uses, as they are on disk. */
export function fingerprint(source: string): string {
    const hash = createHash('sha256');
    for (const file of [source, ...inspectProgram(source).copybooks]) {
        hash.update(readFileSync(file));
        hash.update('\0');
    }
    return hash.digest('hex');
}

export class ProgramPairs {
    /** Reopens the pair waiting for the Engine to produce its Python. */
    private waiting: (() => Promise<boolean>) | undefined;
    /** The header line and actions above each right-hand document. */
    private readonly headers = new Map<string, vscode.Command[]>();
    private readonly changed = new vscode.EventEmitter<void>();
    readonly onDidChangeCodeLenses = this.changed.event;

    /** Programs whose Python is being generated right now. */
    private readonly generating = new Set<string>();

    constructor(
        private readonly context: CommandContext,
        private readonly memory: vscode.Memento,
        private readonly pollMs = 2000
    ) {}

    private key(source: string): string {
        const file = process.platform === 'win32'
            ? source.toLowerCase() : source;
        return `${this.context.api.baseUrl}|${file}`;
    }

    private links(): Record<string, Link> {
        return this.memory.get<Record<string, Link>>(PAIRS_KEY, {});
    }

    async remember(source: string, run: VerificationRun): Promise<void> {
        await this.memory.update(PAIRS_KEY, {
            ...this.links(),
            [this.key(source)]: {
                runId: run.id,
                createdAt: run.created_at,
                fingerprint: fingerprint(source)
            }
        });
        this.waiting = async () => 'python' in await this.candidate(source)
            && (await this.open(source), true);
    }

    provideCodeLenses(document: vscode.TextDocument): vscode.CodeLens[] {
        const top = new vscode.Range(0, 0, 0, 0);
        return (this.headers.get(lensKey(document.uri)) ?? [])
            .map((command) => new vscode.CodeLens(top, command));
    }

    /** The run made from this file, whether or not it still matches it. */
    linkedRun(source: string): number | undefined {
        return this.links()[this.key(source)]?.runId;
    }

    /** The Python of this exact file, or why there is none. */
    async candidate(source: string): Promise<Candidate> {
        const link = this.links()[this.key(source)];
        const none = NOT_YET;
        if (!link) {
            return { reason: none };
        }
        let run: VerificationRun;
        try {
            run = await this.context.api.getRun(link.runId);
        } catch (error) {
            return { reason: errorMessage(error) };
        }
        if (run.created_at !== link.createdAt) {
            return { reason: none };
        }
        if (fingerprint(source) !== link.fingerprint) {
            return {
                reason: 'The COBOL or a copybook changed after run ' +
                    `${run.id}. Its Python belongs to the old version.`
            };
        }
        return pythonOf(run);
    }

    /** The newest run of exactly this file of this snapshot. */
    async projectCandidate(program: ProjectProgram): Promise<Candidate> {
        let runs: VerificationRun[];
        try {
            runs = await this.context.api.getRuns();
        } catch (error) {
            return { reason: errorMessage(error) };
        }
        const [run] = runs
            .filter((item) => item.project_id === program.projectId &&
                item.snapshot_id === program.snapshotId &&
                item.module_path === program.path)
            .sort((a, b) => b.id - a.id);
        return run
            ? pythonOf(run)
            : { reason: NOT_YET };
    }

    async open(source: string): Promise<void> {
        await this.showOrGenerate(
            this.key(source),
            vscode.Uri.file(source),
            path.basename(source),
            await this.candidate(source),
            async () => {
                const run = await createLocalRun(this.context, source);
                await this.remember(source, run);
                return run;
            },
            {
                command: 'verishift.modernize',
                title: '$(play) Modernize to Python',
                arguments: [vscode.Uri.file(source)]
            });
    }

    async openProject(program: ProjectProgram): Promise<void> {
        const { projectId, snapshotId } = program;
        await this.showOrGenerate(
            `${projectId}/${snapshotId}/${program.path}`,
            vscode.Uri.from({
                scheme: 'verishift',
                path: `/project/${projectId}/${snapshotId}/${program.path}`
            }),
            path.posix.basename(program.path),
            await this.projectCandidate(program),
            () => this.context.api.createRun({
                name: path.posix.basename(program.path),
                project_id: projectId,
                snapshot_id: snapshotId,
                module_path: program.path
            }),
            {
                command: 'verishift.modernizeModule',
                title: '$(play) Modernize to Python',
                arguments: [new ProjectFileItem(projectId, snapshotId,
                    { path: program.path, kind: 'program' } as any)]
            });
    }

    /** Waits for the Python of a project program just submitted. */
    expect(program: ProjectProgram): void {
        this.waiting = async () =>
            'python' in await this.projectCandidate(program)
            && (await this.openProject(program), true);
    }

    /**
     * Shows the pair. A program never modernized is sent to the Engine first,
     * once, if the backend says it can translate.
     */
    private async showOrGenerate(
        key: string,
        left: vscode.Uri,
        file: string,
        found: Candidate,
        create: () => Promise<VerificationRun>,
        modernize: vscode.Command
    ): Promise<void> {
        const py = `${path.parse(file).name.toLowerCase()}.py`;
        const busy = {
            reason: `Generating ${py}: waiting for the VeriShift Engine...`
        };
        if (this.generating.has(key)) {
            return this.show(left, file, busy, modernize);
        }
        if (!('reason' in found) || found.reason !== NOT_YET ||
            vscode.workspace.isTrusted === false ||
            !vscode.workspace.getConfiguration('verishift')
                .get<boolean>('autoModernize', true)) {
            return this.show(left, file, found, modernize);
        }
        const available = await this.canTranslate();
        if (available !== true) {
            return this.show(left, file, available === false
                ? {
                    reason: 'Cannot generate Python: the backend has no ' +
                        'translator configured (GEMINI_MODEL, ' +
                        'GEMINI_API_KEY). Nothing was sent.'
                }
                : found, modernize);
        }

        this.generating.add(key);
        let result: Candidate;
        try {
            await this.show(left, file, busy, modernize);
            result = await vscode.window.withProgress(
                {
                    location: vscode.ProgressLocation.Notification,
                    title: `VeriShift: generating ${py}`
                },
                () => this.generate(create));
        } catch (error) {
            result = { reason: errorMessage(error) };
        } finally {
            this.generating.delete(key);
        }
        await this.context.refresh();
        // Do not pull the user away from another program.
        const active = vscode.window.activeTextEditor?.document.uri;
        if (active && active.scheme === left.scheme &&
            active.path !== left.path) {
            vscode.window.showInformationMessage('python' in result
                ? `${py} is ready. Open ${file} to see it.`
                : `${py} was not generated: ${result.reason}`);
            return;
        }
        await this.show(left, file, result, modernize);
    }

    /** Undefined when the backend does not say. */
    private async canTranslate(): Promise<boolean | undefined> {
        try {
            const health = await this.context.api.getHealth() as
                { translation?: { available?: boolean } };
            return health.translation?.available;
        } catch {
            return undefined;
        }
    }

    private async generate(
        create: () => Promise<VerificationRun>
    ): Promise<Candidate> {
        const { id } = await create();
        await this.context.api.translate(id);
        const end = Date.now() + GENERATION_LIMIT_MS;
        let failures = 0;
        for (;;) {
            try {
                const run = await this.context.api.getRun(id);
                failures = 0;
                if (run.python_source || run.status === 'failed' ||
                    run.status === 'completed' || Date.now() > end) {
                    return pythonOf(run);
                }
            } catch (error) {
                // A dropped connection does not stop the run, so ask again.
                const passing = error instanceof ApiError &&
                    (error.kind === 'offline' || error.kind === 'timeout');
                if (!passing || ++failures >= 3) {
                    throw error;
                }
            }
            await new Promise((done) => setTimeout(done, this.pollMs));
        }
    }

    private async show(
        left: vscode.Uri,
        file: string,
        found: Candidate,
        modernize: vscode.Command
    ): Promise<void> {
        const name = path.parse(file).name.toLowerCase();
        const right = vscode.Uri.from('python' in found
            ? {
                scheme: 'verishift',
                path: `/candidate/${found.run.id}/${name}.py`
            }
            : {
                scheme: 'verishift',
                path: `/note/${name} - no Python`,
                query: `${found.reason}\n\nUse "Modernize to Python" above ` +
                    `to create it from ${file}.\n`
            });
        const version = 'python' in found
            ? candidateSha(found.python)!.slice(0, 8) : '';
        this.headers.set(lensKey(right), 'python' in found
            ? [
                {
                    command: '',
                    title: `Python of ${file} · run ${found.run.id} · ` +
                        `candidate ${version}`
                },
                {
                    command: 'verishift.editPython',
                    title: 'Edit Python',
                    arguments: [found.run.id]
                },
                {
                    command: 'verishift.rerun',
                    title: 'Re-run verification',
                    arguments: [found.run.id]
                }
            ]
            : [modernize]);
        this.changed.fire();

        await vscode.window.showTextDocument(left,
            { viewColumn: vscode.ViewColumn.One, preview: false });
        await vscode.window.showTextDocument(right, {
            viewColumn: vscode.ViewColumn.Two,
            preview: !('python' in found),
            preserveFocus: true
        });
        if ('python' in found) {
            this.context.documents.refreshOpenDocuments();
        }
    }

    /** Opens the pair once the Engine has answered. */
    async arrived(): Promise<void> {
        const waiting = this.waiting;
        if (waiting && await waiting() && this.waiting === waiting) {
            this.waiting = undefined;
        }
    }
}

function pythonOf(run: VerificationRun): Candidate {
    return run.python_source
        ? { run, python: run.python_source }
        : {
            reason: `Run ${run.id} has no Python yet ` +
                `(${run.progress?.message ?? run.status}).`
        };
}

export function registerPair(
    context: CommandContext,
    pairs: ProgramPairs
): vscode.Disposable[] {
    let paired: string | undefined;

    // What the COBOL right-click menu does with the run made from that file.
    const forFile = (name: string, command: string) =>
        context.register(name, async (argument) => {
            const uri = argument instanceof vscode.Uri
                ? argument : vscode.window.activeTextEditor?.document.uri;
            if (uri?.scheme !== 'file' || !COBOL.test(uri.fsPath)) {
                throw new Error('Open a .cbl or .cob file first.');
            }
            const id = pairs.linkedRun(uri.fsPath);
            if (id === undefined) {
                throw new Error(`${path.basename(uri.fsPath)} has not been ` +
                    'modernized yet. Choose "Modernize with VeriShift" first.');
            }
            await vscode.commands.executeCommand(command, id);
        });

    return [
        forFile('verishift.fileEvidence', 'verishift.viewEvidence'),
        forFile('verishift.fileCompare', 'verishift.compare'),
        forFile('verishift.fileVerify', 'verishift.rerun'),
        forFile('verishift.fileStudio', 'verishift.openInStudio'),
        context.register('verishift.openPair', async (argument) => {
            const uri = argument instanceof vscode.Uri
                ? argument : vscode.window.activeTextEditor?.document.uri;
            if (uri?.scheme !== 'file' || !COBOL.test(uri.fsPath)) {
                throw new Error('Open a .cbl or .cob file first.');
            }
            await pairs.open(uri.fsPath);
        }),
        vscode.window.onDidChangeActiveTextEditor((editor) => {
            const uri = editor?.document.uri;
            if (uri?.scheme !== 'file') {
                // Everything closed, or another program from Projects: the
                // same file must open its pair again. The Python side keeps it.
                if (!uri || uri.path.startsWith('/project/')) {
                    paired = undefined;
                }
                return;
            }
            const cobol = COBOL.test(uri.fsPath) && vscode.workspace
                .getConfiguration('verishift')
                .get<boolean>('autoOpenPython', true);
            if (cobol && paired !== uri.fsPath) {
                pairs.open(uri.fsPath).catch((error) => {
                    vscode.window.showErrorMessage(
                        `VeriShift: ${errorMessage(error)}`);
                });
            }
            paired = cobol ? uri.fsPath : undefined;
        }),
        vscode.languages.registerCodeLensProvider(
            { scheme: 'verishift' }, pairs),
        context.runs.onDidChangeTreeData(() => {
            pairs.arrived().catch(() => undefined);
        })
    ];
}
