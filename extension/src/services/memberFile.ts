// Writes one mainframe member into a folder, never over a file. No 'vscode' import.
import { createHash } from 'node:crypto';
import type { DatasetContent } from '../models/project';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import * as path from 'node:path';

export interface MemberReference {
    dataset: string;
    member: string;
    host: string;
    backend: string;
}

export interface Saved {
    file: string;
    /** True when the same text was there already and nothing was written. */
    unchanged: boolean;
}

/**
 * Where it goes. The names become a path, so only safe ones pass. A sequential
 * dataset has no member and is named after itself.
 */
export function memberPath(
    root: string, dataset: string, member: string, suffix: string, copy = 1
): string {
    if (!/^[A-Z0-9#$@-]+(\.[A-Z0-9#$@-]+)*$/i.test(dataset) ||
        member !== '' && !/^[A-Z0-9#$@]{1,8}$/i.test(member)) {
        throw new Error(`Not a dataset member name: ${dataset}(${member})`);
    }
    const name = (member || dataset).toUpperCase() + (copy > 1 ? `-${copy}` : '') + suffix;
    return member ? path.join(root, dataset.toUpperCase(), name) : path.join(root, name);
}

/** The bytes, only if they are what the backend said it read. */
export function decodeContent(answer: DatasetContent): Buffer {
    const bytes = Buffer.from(answer.content, 'base64');
    const hash = createHash('sha256').update(bytes).digest('hex');
    let good = bytes.length === answer.byte_length && hash === answer.sha256;
    if (good && answer.record_lengths) {
        const framed = createHash('sha256');
        let at = 0;
        for (const length of answer.record_lengths) {
            const prefix = Buffer.alloc(4);
            prefix.writeUInt32BE(length);
            framed.update(prefix).update(bytes.subarray(at, at + length));
            at += length;
        }
        good = at === bytes.length && framed.digest('hex') === answer.framed_sha256;
    }
    if (!good) {
        throw new Error('The content does not match its length or checksum. Nothing was saved.');
    }
    return bytes;
}

/**
 * Saves the text and, beside it, where it came from. Returns undefined when
 * the file exists with other text; ask, then call again with keepBoth.
 */
export async function saveMember(
    root: string,
    reference: MemberReference,
    suffix: string,
    text: string | Buffer,
    keepBoth = false,
    /** Kept in the source reference, for example record lengths. */
    details: object = {}
): Promise<Saved | undefined> {
    for (let copy = 1; copy <= 99; copy++) {
        const file = memberPath(root, reference.dataset, reference.member, suffix, copy);
        await mkdir(path.dirname(file), { recursive: true });
        try {
            await writeFile(file, text, { flag: 'wx' }); // fails when it exists
        } catch (error) {
            if ((error as NodeJS.ErrnoException).code !== 'EEXIST') {
                throw error;
            }
            if ((await readFile(file)).equals(Buffer.from(text))) {
                return { file, unchanged: true };
            }
            if (!keepBoth) {
                return undefined;
            }
            continue;
        }
        await writeFile(`${file}.source.json`, JSON.stringify({
            ...reference,
            ...details,
            retrieved_at: new Date().toISOString(),
            sha256: createHash('sha256').update(text).digest('hex'),
            note: 'Read from a mainframe. Check reuse terms before sharing or committing.'
        }, null, 2));
        return { file, unchanged: false };
    }
    throw new Error('There are already 99 copies of this member here.');
}
