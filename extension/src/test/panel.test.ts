// All data here is MOCK DATA.
import { commandFor, script } from './fakeVscode';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { registerAssurance } from '../commands/assurance';
import { CommandContext } from '../commands/context';

const vscode = require('vscode');
const ran: unknown[][] = [];
let provider: any;
vscode.commands.executeCommand = async (...args: unknown[]) => { ran.push(args); };
vscode.window.createOutputChannel = () =>
    ({ appendLine() {}, clear() {}, show() {}, dispose() {} });
vscode.window.registerWebviewViewProvider = (_: string, value: unknown) => {
    provider = value;
    return { dispose() {} };
};
vscode.ViewColumn = { One: 1, Two: 2 };
vscode.Uri = { from: (parts: unknown) => parts };

const tick = () => new Promise((done) => setImmediate(done));

function setUp() {
    const state = { status: 'completed', down: false };
    let changed = () => {};
    const api = {
        getRun: async (id: number) => {
            if (state.down) { throw new Error('MOCK backend down'); }
            return {
                id, name: `MOCK run ${id}`, status: state.status,
                cobol_source: 'x', python_source: id === 2 ? null : 'y'
            };
        },
        getEvidence: async () => ({
            evidence: null, verification: null, mutation: null,
            stale: false, stale_reasons: []
        }),
        deployments: { capabilities: async () => ({ environment: 'mock' }) }
    };
    const runs = {
        onDidChangeTreeData: (listener: () => void) => {
            changed = listener;
            return { dispose() {} };
        }
    };
    registerAssurance(new CommandContext(
        api as any, runs as any, {} as any, {} as any));

    let send: (action: string) => Promise<void> = async () => {};
    const webview = {
        html: '', options: {},
        onDidReceiveMessage: (listener: typeof send) => { send = listener; }
    };
    provider.resolveWebviewView({
        webview, visible: true,
        onDidDispose() {}, onDidChangeVisibility() {}
    });
    ran.length = 0;
    return {
        state, webview,
        open: (id: number) => commandFor('verishift.openWorkbench')(id),
        press: (action: string) => send(action),
        runsChanged: async () => { changed(); await tick(); await tick(); }
    };
}

const acceptedRun = () =>
    ran.find(([name]) => name === 'verishift.accept')?.[1];

test('buttons act on the run that is shown, not one that failed to open',
    async () => {
        const panel = setUp();
        await panel.open(1);
        script([]);
        await panel.open(2); // no Python: refused
        await panel.press('accept');
        assert.match(panel.webview.html, /run 1/);
        assert.equal(acceptedRun(), 1);
    });

test('the panel follows a run that finishes later', async () => {
    const panel = setUp();
    panel.state.status = 'running';
    await panel.open(1);
    panel.state.status = 'completed';
    await panel.runsChanged();
    assert.match(panel.webview.html, /completed/);
});

test('a backend failure after a button is shown in the panel', async () => {
    const panel = setUp();
    await panel.open(1);
    panel.state.down = true;
    await panel.press('trace');
    assert.match(panel.webview.html, /MOCK backend down/);
});
