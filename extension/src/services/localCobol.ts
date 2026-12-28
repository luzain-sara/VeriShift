// Compiles and runs COBOL with the GnuCOBOL installed on this machine.
// No 'vscode' import. Programs are always started with an argument list,
// never through a shell.
import { execFile, spawn } from 'node:child_process';
import { existsSync, readFileSync, statSync } from 'node:fs';
import * as path from 'node:path';
import { copyTarget } from './copybooks';

const MAX_OUTPUT = 1_000_000;
const COPY_EXTENSIONS = ['', '.cpy', '.CPY', '.copy', '.cbl'];

const isFile = (file: string) => existsSync(file) && statSync(file).isFile();

/** The configured compiler, or the first cobc on PATH. */
export function findCobc(
    configured: string,
    env: NodeJS.ProcessEnv = process.env
): string | undefined {
    if (configured) {
        return path.isAbsolute(configured) && isFile(configured)
            ? configured : undefined;
    }
    const name = process.platform === 'win32' ? 'cobc.exe' : 'cobc';
    return (env.PATH ?? env.Path ?? '')
        .split(path.delimiter)
        // A relative entry could pick up a program from the project folder.
        .filter((folder) => path.isAbsolute(folder))
        .map((folder) => path.join(folder, name))
        .find(isFile);
}

/** The compiler's own DLLs must be on PATH, also for what it builds. */
export function cobolEnv(
    cobc: string,
    env: NodeJS.ProcessEnv = process.env
): NodeJS.ProcessEnv {
    const bin = path.dirname(cobc);
    const gcc = path.join(bin, '..', 'mingw64', 'bin');
    const key = Object.keys(env)
        .find((name) => name.toUpperCase() === 'PATH') ?? 'PATH';
    return {
        ...env,
        [key]: [bin, ...(existsSync(gcc) ? [gcc] : []), env[key] ?? '']
            .join(path.delimiter)
    };
}

interface Finished {
    code: number;
    stdout: string;
    stderr: string;
}

const execute = (
    file: string, args: string[], env: NodeJS.ProcessEnv, cwd?: string
) => new Promise<Finished>((done) => {
    execFile(file, args, { env, cwd, timeout: 60_000, windowsHide: true },
        (error, stdout, stderr) => done({
            code: error ? (typeof error.code === 'number' ? error.code : -1) : 0,
            stdout,
            stderr: stderr || (error && typeof error.code !== 'number'
                ? error.message : '')
        }));
});

export async function cobcVersion(cobc: string): Promise<string> {
    const { code, stdout, stderr } =
        await execute(cobc, ['--version'], cobolEnv(cobc));
    if (code !== 0) {
        throw new Error(`The compiler does not start: ${stderr}`);
    }
    return stdout.split(/\r?\n/)[0];
}

export interface Copybooks {
    files: string[];
    missing: string[];
}

/** Every copybook the program names, including those inside copybooks. */
export function findCopybooks(source: string, folders: string[]): Copybooks {
    const files: string[] = [];
    const missing: string[] = [];
    const seen = new Set<string>();
    const pending = [source];
    while (pending.length) {
        for (const line of readFileSync(pending.pop()!, 'utf8').split('\n')) {
            const name = copyTarget(line);
            if (!name || seen.has(name.toUpperCase())) {
                continue;
            }
            seen.add(name.toUpperCase());
            const found = folders
                .flatMap((folder) => COPY_EXTENSIONS
                    .map((extension) => path.join(folder, name + extension)))
                .find(isFile);
            if (found) {
                files.push(found);
                pending.push(found);
            } else {
                missing.push(name);
            }
        }
    }
    return { files, missing };
}

export interface Diagnostic {
    file: string;
    line: number;
    severity: 'error' | 'warning';
    message: string;
}

export function parseDiagnostics(text: string): Diagnostic[] {
    return text.split(/\r?\n/).flatMap((line) => {
        const match = /^(.+?):(\d+): (error|warning): (.*)$/.exec(line);
        return match
            ? [{
                file: match[1], line: Number(match[2]),
                severity: match[3] as Diagnostic['severity'],
                message: match[4]
            }]
            : [];
    });
}

export interface Compilation {
    ok: boolean;
    format: 'free' | 'fixed';
    messages: string;
}

export async function compileCobol(
    cobc: string,
    source: string,
    executable: string,
    copyFolders: string[]
): Promise<Compilation> {
    const attempt = async (format: Compilation['format']) => {
        const { code, stdout, stderr } = await execute(cobc, [
            '-x', '-Wall', ...(format === 'free' ? ['-free'] : []),
            ...copyFolders.flatMap((folder) => ['-I', folder]),
            '-o', executable, source
        ], cobolEnv(cobc), path.dirname(executable));
        return { ok: code === 0, format, messages: `${stdout}${stderr}`.trim() };
    };
    // The Engine's sandbox tries free format first, then fixed.
    const free = await attempt('free');
    return free.ok ? free : attempt('fixed');
}

export interface Outcome {
    status: 'finished' | 'failed' | 'timed out' | 'cancelled';
    exitCode: number | null;
    durationMs: number;
    stdout: string;
    stderr: string;
}

export interface Running {
    write(text: string): void;
    endInput(): void;
    cancel(): void;
    done: Promise<Outcome>;
}

export function startProgram(
    executable: string,
    env: NodeJS.ProcessEnv,
    timeoutMs: number,
    onOutput: (text: string) => void = () => {}
): Running {
    const started = Date.now();
    const child = spawn(executable, [], {
        env, cwd: path.dirname(executable), windowsHide: true
    });
    let stopped: 'timed out' | 'cancelled' | undefined;
    let stdout = '';
    let stderr = '';
    const stop = (why: 'timed out' | 'cancelled') => {
        stopped ??= why;
        child.kill();
    };
    const timer = setTimeout(() => stop('timed out'), timeoutMs);
    const collect = (add: (text: string) => void) => (data: Buffer) => {
        const text = data.toString('utf8');
        add(text);
        onOutput(text);
        if (stdout.length + stderr.length > MAX_OUTPUT) {
            stop('cancelled');
        }
    };
    child.stdout.on('data', collect((text) => { stdout += text; }));
    child.stderr.on('data', collect((text) => { stderr += text; }));
    // The program may end without reading what was typed.
    child.stdin.on('error', () => {});

    const done = new Promise<Outcome>((resolve) => {
        const finish = (exitCode: number | null, problem = '') => {
            clearTimeout(timer);
            resolve({
                status: stopped ??
                    (exitCode === 0 ? 'finished' : 'failed'),
                exitCode,
                durationMs: Date.now() - started,
                stdout,
                stderr: stderr + problem
            });
        };
        child.on('error', (error) => finish(null, error.message));
        child.on('close', (code) => finish(code));
    });

    return {
        write: (text) => { child.stdin.write(text); },
        endInput: () => { child.stdin.end(); },
        cancel: () => stop('cancelled'),
        done
    };
}
