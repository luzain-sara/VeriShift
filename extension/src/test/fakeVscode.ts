// A minimal stand-in for the 'vscode' module, which exists only inside VS Code.
// Import this file before any file that imports 'vscode'.
import Module from 'node:module';

const settings: Record<string, unknown> = {};

export function setSetting(key: string, value: unknown): void {
    settings[key] = value;
}

/** Requests a test recorded. */
export const sent: { path: string; body?: unknown }[] = [];

const commands = new Map<string, (...args: unknown[]) => Promise<void>>();
export const commandFor = (name: string) => commands.get(name)!;

/** The text the next opened document holds; a test may change it. */
export const editor = { text: '' };

const document = {
    uri: { toString: () => 'untitled:Untitled-1' },
    getText: () => editor.text
};

let buttons: (string | undefined)[] = [];
let picks: unknown[] = [];
let shown: string[] = [];

/** The items of every pick list shown, for tests that look at them. */
export const offered: any[][] = [];
/** The folder the next open dialog returns. */
export const dialog: { folder?: string } = {};

/** Answers for the next dialogs and pick lists. Returns the messages shown. */
export function script(
    nextButtons: (string | undefined)[],
    nextPicks: unknown[] = []
): string[] {
    buttons = [...nextButtons];
    picks = [...nextPicks];
    sent.length = 0;
    offered.length = 0;
    return shown = [];
}

const message = async (
    text: string,
    options?: { detail?: string },
    ...items: string[]
) => {
    shown.push([text, options?.detail].filter(Boolean).join('\n'));
    return items.length ? buttons.shift() : undefined;
};

const fake = {
    TabInputText: class {},
    Uri: class {
        static from = (parts: unknown) => parts;
        static file = (fsPath: string) => ({ scheme: 'file', fsPath });
    },
    ViewColumn: { One: 1, Two: 2 },
    commands: {
        executeCommand: async () => undefined,
        registerCommand: (
            name: string,
            action: (...args: unknown[]) => Promise<void>
        ) => {
            commands.set(name, action);
            return { dispose() {} };
        }
    },
    window: {
        tabGroups: { all: [] },
        activeTextEditor: { document },
        showTextDocument: async () => undefined,
        showInputBox: async () => undefined,
        showInformationMessage: message,
        showWarningMessage: message,
        showErrorMessage: message,
        // A function chooses from the items it is shown.
        showQuickPick: async (items: any[]) => {
            offered.push(items);
            const next = picks.shift();
            return typeof next === 'function' ? next(items) : next;
        },
        showOpenDialog: async () => dialog.folder
            ? [{ fsPath: dialog.folder }] : undefined,
        withProgress: async (_: unknown, task: Function) => task(
            { report() {} }, { isCancellationRequested: false })
    },
    ProgressLocation: { Notification: 15 },
    languages: { registerCodeLensProvider: () => ({ dispose() {} }) },
    Range: class { constructor(...at: number[]) { void at; } },
    CodeLens: class {
        constructor(readonly range: unknown, readonly command: unknown) {}
    },
    workspace: {
        registerTextDocumentContentProvider: () => ({ dispose() {} }),
        workspaceFolders: undefined,
        textDocuments: [],
        openTextDocument: async (options: { content: string }) => {
            editor.text = options.content;
            return document;
        },
        onDidCloseTextDocument: () => ({ dispose() {} }),
        getConfiguration: (section: string) => ({
            get: (key: string, fallback: unknown) =>
                settings[`${section}.${key}`] ?? fallback
        })
    },
    TreeItem: class {
        constructor(readonly label: string) {}
    },
    ThemeIcon: class {
        constructor(readonly id: string) {}
    },
    TreeItemCollapsibleState: { None: 0, Collapsed: 1 },
    EventEmitter: class {
        private readonly listeners: (() => void)[] = [];
        event = (listener: () => void) => { this.listeners.push(listener); };
        fire() { this.listeners.forEach((listener) => listener()); }
    }
};

const loader = Module as unknown as {
    _load(request: string, ...rest: unknown[]): unknown;
};
const originalLoad = loader._load;
loader._load = function (request, ...rest) {
    return request === 'vscode'
        ? fake
        : originalLoad.call(this, request, ...rest);
};
