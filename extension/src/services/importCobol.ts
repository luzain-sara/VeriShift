// Copies a COBOL program and its copybooks into the workspace.
// No 'vscode' import. The originals are only ever read.
import { createHash } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import { copyFile, mkdir, writeFile } from 'node:fs/promises';
import * as path from 'node:path';
import { findCopybooks } from './localCobol';

export interface ImportPlan {
    program: string;
    sourcePath: string;
    bytes: number;
    lines: number;
    format: 'fixed' | 'free';
    sha256: string;
    /** Copybook files found, and names that were not. */
    copybooks: string[];
    missing: string[];
}

/** Where copybooks are usually kept, near the program. */
function folders(source: string): string[] {
    const root = path.dirname(source);
    return [root, ...['COPYBOOK', 'copybooks', 'cpy'].flatMap((name) =>
        [path.join(root, name), path.join(root, '..', name)])];
}

/** `chosen` maps a copybook name to a file the user picked for it. */
export function inspectProgram(
    source: string,
    chosen: ReadonlyMap<string, string> = new Map()
): ImportPlan {
    const data = readFileSync(source);
    let text: string;
    try {
        text = new TextDecoder('utf-8', { fatal: true }).decode(data);
    } catch {
        throw new Error(
            'The file is not UTF-8 text. Convert it (from EBCDIC, for ' +
            'example) before importing.');
    }
    if (!text.trim()) {
        throw new Error('The file is empty.');
    }
    if (!/PROCEDURE\s+DIVISION|PROGRAM-ID/i.test(text)) {
        throw new Error('This does not look like a COBOL program.');
    }
    const lines = text.replace(/\r/g, '').replace(/\n$/, '').split('\n');
    // Fixed format keeps columns 1-6 for numbers or spaces.
    const free = />>\s*SOURCE\b.*\bFREE\b/i.test(text) || lines.some(
        (line) => line.trim() && !/^([ \d]{6}|.{6}[*/]|\s*\*>)/.test(line));
    const name = /PROGRAM-ID\.?\s+["']?([A-Za-z0-9-]{1,30})/i.exec(text)?.[1];
    const found = findCopybooks(source, folders(source));
    const picked = found.missing.filter((item) => chosen.has(item));

    return {
        program: (name ?? path.parse(source).name)
            .toUpperCase().replace(/[^A-Z0-9-]/g, '-'),
        sourcePath: source,
        bytes: data.length,
        lines: lines.length,
        format: free ? 'free' : 'fixed',
        sha256: createHash('sha256').update(data).digest('hex'),
        copybooks: [...found.files, ...picked.map((item) => chosen.get(item)!)],
        missing: found.missing.filter((item) => !chosen.has(item))
    };
}

/**
 * Writes modernization/<PROGRAM>/source, never over an earlier import: a
 * second one of the same program gets <PROGRAM>-2.
 */
export async function saveImport(
    plan: ImportPlan,
    workspace: string,
    chosen: ReadonlyMap<string, string> = new Map(),
    now = new Date()
): Promise<{ folder: string; source: string }> {
    const base = path.join(workspace, 'modernization', plan.program);
    let folder = base;
    for (let n = 2; existsSync(folder); n++) {
        folder = `${base}-${n}`;
    }
    const target = path.join(folder, 'source');
    await mkdir(target, { recursive: true });

    const source = path.join(target, path.basename(plan.sourcePath));
    await copyFile(plan.sourcePath, source);
    const renamed = new Map([...chosen].map(([name, file]) =>
        [file, `${name}.cpy`]));
    for (const file of plan.copybooks) {
        await copyFile(file,
            path.join(target, renamed.get(file) ?? path.basename(file)));
    }
    await writeFile(path.join(folder, 'import.json'), JSON.stringify(
        { ...plan, importedAt: now.toISOString() }, null, 2));
    return { folder, source };
}

/** What the user is shown before and after importing. */
export function describeImport(plan: ImportPlan): string {
    return [
        `Program: ${plan.program}`,
        `From: ${plan.sourcePath}`,
        `Size: ${plan.bytes} bytes, ${plan.lines} lines`,
        `Format: looks like ${plan.format} format`,
        `Copybooks: ${plan.copybooks.map((file) => path.basename(file))
            .join(', ') || 'none'}`,
        ...(plan.missing.length
            ? [`MISSING copybooks: ${plan.missing.join(', ')}`]
            : [])
    ].join('\n');
}
