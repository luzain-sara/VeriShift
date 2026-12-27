// Which edited documents belong to which run, so that "Edit Python" still works
// after VS Code restarts. No 'vscode' import.

export interface EditSession {
    runId: number;
    /** The candidate the user started from, to notice someone else's edit. */
    base: string;
    /** Run numbers mean nothing on another backend. */
    backend: string;
}

/**
 * The saved sessions whose document is still open. Untitled names such as
 * "Untitled-1" are reused, so one that is gone must not be kept.
 */
export function restoreEdits(
    saved: [string, EditSession][],
    openDocuments: ReadonlySet<string>
): Map<string, EditSession> {
    return new Map(saved.filter(([uri]) => openDocuments.has(uri)));
}
