import { createHash } from 'node:crypto';

/** How the backend identifies a Python candidate: SHA-256 of its UTF-8 bytes. */
export function candidateSha(source: string | null | undefined): string | undefined {
    return source == null
        ? undefined
        : createHash('sha256').update(source, 'utf8').digest('hex');
}
