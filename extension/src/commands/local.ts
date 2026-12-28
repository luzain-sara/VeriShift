// Local compile and run. This is REAL execution on this machine, not on a
// mainframe and not the backend's verification.
import * as vscode from 'vscode';
import { createHash } from 'node:crypto';
import { mkdir, readFile } from 'node:fs/promises';
import * as path from 'node:path';
import {
    cobcVersion,
    cobolEnv,
    compileCobol,
    findCobc,
    findCopybooks,
    Outcome,
    parseDiagnostics,
    startProgram
} from '../services/localCobol';
import { CommandContext } from './context';

const COBOL = /\.(cbl|cob|cobol)$/i;
const HISTORY_KEY = 'localExecutions';
const LABEL = 'REAL LOCAL EXECUTION (this computer, not a mainframe)';

interface Built {
    cobc: string;
    source: string;
    executable: string;
}

interface Execution {
    id: number;
    program: string;
    started: string;
    ended: string;
    status: Outcome['status'];
    exitCode: number | null;
    durationMs: number;
    stdout: string;
    stderr: string;
}

export function registerLocal(
    context: CommandContext,
    /** Where executables are built, away from the sources. */
    storage: string,
    memory: vscode.Memento
): vscode.Disposable[] {
    const output = vscode.window.createOutputChannel('VeriShift Local');
    const problems = vscode.languages.createDiagnosticCollection('cobc');

    const log = (text: string) => {
        output.appendLine(text);
        output.show(true);
    };

    /** The saved COBOL file the command is about. */
    const target = async (argument: unknown) => {
        if (!vscode.workspace.isTrusted) {
            throw new Error(
                'Trust this folder first: compiling and running uses its code.');
        }
        const uri = argument instanceof vscode.Uri
            ? argument : vscode.window.activeTextEditor?.document.uri;
        if (!uri || uri.scheme !== 'file' || !COBOL.test(uri.fsPath)) {
            throw new Error(
                'Open a .cbl or .cob file from your computer first.');
        }
        const open = vscode.workspace.textDocuments
            .find((document) => document.uri.toString() === uri.toString());
        if (open?.isDirty) {
            throw new Error('Save the file first, then try again.');
        }
        return uri.fsPath;
    };

    const compile = async (source: string): Promise<Built | undefined> => {
        const settings = vscode.workspace.getConfiguration('verishift');
        const cobc = findCobc(settings.get<string>('cobcPath', ''));
        if (!cobc) {
            throw new Error(
                'GnuCOBOL (cobc) was not found. Install it, or set ' +
                '"verishift.cobcPath" to the full path of cobc.');
        }
        const root = path.dirname(source);
        const elsewhere = await vscode.workspace.findFiles(
            '**/*.{cpy,CPY,copy}', '**/node_modules/**', 200);
        // The program's own folder first, then the usual neighbours.
        const folders = [...new Set([
            root,
            ...['COPYBOOK', 'copybooks', 'cpy'].flatMap((name) =>
                [path.join(root, name), path.join(root, '..', name)]),
            ...elsewhere.map((uri) => path.dirname(uri.fsPath))
        ])];
        const copybooks = findCopybooks(source, folders);

        log(`\n== Compile ${source}`);
        log(`Compiler: ${cobc}\n${await cobcVersion(cobc)}`);
        log(`Copybooks: ${copybooks.files.join(', ') || 'none found'}`);
        problems.clear();
        // Only a hint: the compiler has the last word.
        if (copybooks.missing.length) {
            log(`Copybooks not found: ${copybooks.missing.join(', ')}. ` +
                'Put them next to the program or in a COPYBOOK folder.');
        }

        const folder = path.join(storage,
            createHash('sha256').update(source).digest('hex').slice(0, 12));
        await mkdir(folder, { recursive: true });
        const executable = path.join(folder, path.basename(source)
            .replace(COBOL, process.platform === 'win32' ? '.exe' : ''));
        const result = await compileCobol(cobc, source, executable,
            [...new Set(copybooks.files.map((file) => path.dirname(file)))]);

        const found = new Map<string, vscode.Diagnostic[]>();
        for (const item of parseDiagnostics(result.messages)) {
            const range = new vscode.Range(
                item.line - 1, 0, item.line - 1, 200);
            found.set(item.file, [...found.get(item.file) ?? [],
                new vscode.Diagnostic(range, item.message,
                    item.severity === 'error'
                        ? vscode.DiagnosticSeverity.Error
                        : vscode.DiagnosticSeverity.Warning)]);
        }
        for (const [file, items] of found) {
            problems.set(vscode.Uri.file(path.resolve(root, file)), items);
        }

        if (result.messages) {
            log(result.messages);
        }
        if (!result.ok) {
            log('Compilation FAILED.');
            vscode.window.showErrorMessage(
                'VeriShift: compilation failed. See Problems and Output.');
            return undefined;
        }
        log(`Compilation succeeded (${result.format} format).`);
        log(`Executable: ${executable}`);
        return { cobc, source, executable };
    };

    const record = async (execution: Execution) => {
        await memory.update(HISTORY_KEY,
            [execution, ...memory.get<Execution[]>(HISTORY_KEY, [])]
                .slice(0, 50));
        log([
            `\n== ${LABEL}`,
            `Execution ${execution.id}: ${execution.program}`,
            `Started ${execution.started}, ended ${execution.ended}`,
            `Status: ${execution.status}, exit code ${execution.exitCode}, ` +
            `${execution.durationMs} ms`,
            `Output:\n${execution.stdout || '(none)'}`,
            ...(execution.stderr ? [`Errors:\n${execution.stderr}`] : [])
        ].join('\n'));
    };

    /** A terminal that passes what is typed to the program and keeps both. */
    const runInTerminal = (built: Built) => {
        const written = new vscode.EventEmitter<string>();
        const show = (text: string) =>
            written.fire(text.replace(/\r?\n/g, '\r\n'));
        const seconds = vscode.workspace.getConfiguration('verishift')
            .get<number>('runTimeoutSeconds', 60);
        const name = path.basename(built.source);
        let running: ReturnType<typeof startProgram> | undefined;
        let line = '';

        const terminal = vscode.window.createTerminal({
            name: `COBOL ${name}`,
            pty: {
                onDidWrite: written.event,
                open: () => {
                    const started = new Date().toISOString();
                    show(`${LABEL}\nType the input and press Enter. ` +
                        'Ctrl+C stops the program.\n\n');
                    running = startProgram(built.executable,
                        cobolEnv(built.cobc), seconds * 1000, show);
                    void running.done.then(async (outcome) => {
                        running = undefined;
                        show(`\n[${outcome.status}, exit code ` +
                            `${outcome.exitCode}, ${outcome.durationMs} ms]\n`);
                        await record({
                            id: Date.now(), program: built.source, started,
                            ended: new Date().toISOString(), ...outcome
                        });
                    });
                },
                close: () => running?.cancel(),
                handleInput: (data: string) => {
                    for (const key of data) {
                        if (!running) {
                            return;
                        }
                        if (key === '\x03') {
                            running.cancel();
                        } else if (key === '\x1a') {
                            running.endInput();
                        } else if (key === '\r' || key === '\n') {
                            show('\n');
                            running.write(`${line}\n`);
                            line = '';
                        } else if (key === '\x7f' || key === '\b') {
                            if (line) {
                                line = line.slice(0, -1);
                                written.fire('\b \b');
                            }
                        } else if (key >= ' ') {
                            line += key;
                            written.fire(key);
                        }
                    }
                }
            }
        });
        terminal.show();
    };

    return [
        output,
        problems,
        context.register('verishift.compileCobol', async (argument) => {
            const built = await compile(await target(argument));
            if (built) {
                vscode.window.showInformationMessage(
                    `Compiled ${path.basename(built.source)}.`);
            }
        }),
        context.register('verishift.runCobol', async (argument) => {
            const source = await target(argument);
            // Built again each time, so an old program is never run.
            const built = await compile(source);
            if (!built || await vscode.window.showWarningMessage(
                `Run ${path.basename(source)} on this computer?`,
                {
                    modal: true,
                    detail: 'The program runs with your user rights. Run it ' +
                        'only if you trust where it came from.'
                },
                'Run'
            ) !== 'Run') {
                return;
            }
            runInTerminal(built);
        }),
        context.register('verishift.localHistory', async () => {
            const history = memory.get<Execution[]>(HISTORY_KEY, []);
            const document = await vscode.workspace.openTextDocument({
                content: [LABEL, '', ...history.map((item) =>
                    `${item.started}  ${path.basename(item.program)}  ` +
                    `${item.status}  exit ${item.exitCode}  ` +
                    `${item.durationMs} ms  output: ` +
                    JSON.stringify(item.stdout.trim()))].join('\n')
            });
            await vscode.window.showTextDocument(document);
        })
    ];
}
