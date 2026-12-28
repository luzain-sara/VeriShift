// A local COBOL file on the left and the Python made from it on the right.
import * as vscode from 'vscode';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import * as path from 'node:path';
import { errorMessage } from '../api/request';
import { VerificationRun } from '../models/run';
import { candidateSha } from '../services/candidate';
import { inspectProgram } from '../services/importCobol';
import { CommandContext } from './context';

const PAIRS_KEY = 'programRuns';
const COBOL = /\.(cbl|cob|cobol)$/i;
// Programs brought in with "Import COBOL Program" pair by themselves.
const IMPORTED = /[\\/]modernization[\\/][^\\/]+[\\/]source[\\/][^\\/]+$/;

/** Which run was made from a file, and from which version of it. */
interface Link {
    runId: number;
    /** A restarted backend can give the same number to another run. */
    createdAt: string;
    fingerprint: string;
}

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
    /** The file waiting for the Engine to produce its Python. */
    private waiting: string | undefined;

    constructor(
        private readonly context: CommandContext,
        private readonly memory: vscode.Memento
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
        this.waiting = source;
    }

    /** The Python of this exact file, or why there is none. */
    async candidate(source: string): Promise<
        { run: VerificationRun; python: string } | { reason: string }
    > {
        const link = this.links()[this.key(source)];
        const none = 'This program has not been modernized yet.';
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
        return run.python_source
            ? { run, python: run.python_source }
            : {
                reason: `Run ${run.id} has no Python yet ` +
                    `(${run.progress?.message ?? run.status}).`
            };
    }

    async open(source: string): Promise<void> {
        const found = await this.candidate(source);
        const name = path.parse(source).name.toLowerCase();
        const right = vscode.Uri.from('python' in found
            ? {
                scheme: 'verishift',
                path: `/candidate/${found.run.id}/${name}.py`
            }
            : {
                scheme: 'verishift',
                path: `/note/${name} - no Python`,
                query: `${found.reason}\n\nTo create it, right-click ` +
                    `${path.basename(source)} and choose ` +
                    '"Modernize with VeriShift".\n'
            });
        await vscode.window.showTextDocument(vscode.Uri.file(source),
            { viewColumn: vscode.ViewColumn.One, preview: false });
        await vscode.window.showTextDocument(right, {
            viewColumn: vscode.ViewColumn.Two,
            preview: !('python' in found),
            preserveFocus: true
        });
        if ('python' in found) {
            this.context.documents.refreshOpenDocuments();
            vscode.window.setStatusBarMessage(
                `${name}.py: run ${found.run.id}, candidate ` +
                candidateSha(found.python)!.slice(0, 8), 8000);
        }
    }

    /** Opens the pair once the Engine has answered. */
    async arrived(): Promise<void> {
        const source = this.waiting;
        if (source && 'python' in await this.candidate(source)) {
            this.waiting = undefined;
            await this.open(source);
        }
    }
}

export function registerPair(
    context: CommandContext,
    pairs: ProgramPairs
): vscode.Disposable[] {
    let paired: string | undefined;

    return [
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
                return; // The Python side, or nothing: keep the pair.
            }
            const imported = COBOL.test(uri.fsPath) &&
                IMPORTED.test(uri.fsPath);
            if (imported && paired !== uri.fsPath) {
                pairs.open(uri.fsPath).catch((error) => {
                    vscode.window.showErrorMessage(
                        `VeriShift: ${errorMessage(error)}`);
                });
            }
            paired = imported ? uri.fsPath : undefined;
        }),
        context.runs.onDidChangeTreeData(() => {
            pairs.arrived().catch(() => undefined);
        })
    ];
}
