// Finding the copybook that a COBOL line names. No 'vscode' import.

/** The name after COPY on this line, unless the line is a comment. */
export function copyTarget(line: string): string | undefined {
    if (/^.{6}[*/]/.test(line)) {
        return undefined;
    }
    const match = /(?<![\w-])COPY\s+["']?([A-Za-z0-9#$@_-]+)/i
        .exec(line.split('*>')[0]);
    return match?.[1];
}

export type DatasetKind = 'program' | 'copybook' | 'jcl' | 'other';

/** A guess from the last part of the dataset name, as sites usually name them. */
export function datasetKind(name: string): DatasetKind {
    const last = name.toUpperCase().split('.').pop() ?? '';
    if (/^(CPY|COPY|COPYLIB|COPYBOOK)$/.test(last)) {
        return 'copybook';
    }
    if (/^(JCL|JCLLIB|CNTL|PROCLIB)$/.test(last)) {
        return 'jcl';
    }
    return /^(CBL|COB|COBOL|SRC|SOURCE)$/.test(last) ? 'program' : 'other';
}
