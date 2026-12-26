import { SourceFile } from '../models/project';

const SOURCE_FILE = /\.(cbl|cob|cobol|cpy|copy)$/i;
const SKIPPED_FOLDERS = new Set(['.git', 'node_modules']);
// The backend's own limit for one import (projects/ingest.py).
const MAX_FILES = 200;

export interface Folder {
    /** The entries of a folder; path is relative, '' for the chosen one. */
    list(path: string): Promise<{ name: string; isFolder: boolean }[]>;
    read(path: string): Promise<Uint8Array>;
}

/** The COBOL programs and copybooks under a folder, with relative paths. */
export async function collectSources(folder: Folder): Promise<SourceFile[]> {
    const paths: string[] = [];
    const walk = async (parent: string) => {
        for (const entry of await folder.list(parent)) {
            const path = parent ? `${parent}/${entry.name}` : entry.name;
            if (entry.isFolder) {
                if (!SKIPPED_FOLDERS.has(entry.name)) {
                    await walk(path);
                }
            } else if (SOURCE_FILE.test(entry.name)) {
                paths.push(path);
                if (paths.length > MAX_FILES) {
                    throw new Error(
                        `The folder has more than ${MAX_FILES} COBOL files. ` +
                        'Choose a smaller folder.');
                }
            }
        }
    };
    await walk('');

    if (paths.length === 0) {
        throw new Error('No COBOL programs or copybooks in that folder.');
    }

    const decoder = new TextDecoder('utf-8', { fatal: true });
    const files: SourceFile[] = [];
    for (const path of paths.sort()) {
        const bytes = await folder.read(path);
        let content: string;
        try {
            content = decoder.decode(bytes);
        } catch {
            throw new Error(`${path} is not UTF-8 text.`);
        }
        files.push({ path, content: content.replace(/\r\n/g, '\n') });
    }
    return files;
}
