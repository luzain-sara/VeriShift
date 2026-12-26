// A minimal stand-in for the 'vscode' module, which exists only inside VS Code.
// Import this file before any file that imports 'vscode'.
import Module from 'node:module';

const settings: Record<string, unknown> = {};

export function setSetting(key: string, value: unknown): void {
    settings[key] = value;
}

const fake = {
    workspace: {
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
