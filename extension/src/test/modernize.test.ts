// All runs and Python here are MOCK DATA.
import { commandFor, script } from './fakeVscode';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CommandContext } from '../commands/context';
import { registerModernize } from '../commands/modernize';

const vscode = require('vscode');

const COBOL = '       PROGRAM-ID. FEE.\n';
const files: Record<string, string> = {
    py: 'print(1)\r\n',
    json: '[{"id":"one","stdin":"1\\n","origin":"manual"}]'
};
vscode.workspace.openTextDocument =
    async () => ({ getText: () => COBOL, isDirty: false });
vscode.window.showOpenDialog = async (options: any) =>
    [Object.keys(options.filters)[0] === 'Python' ? 'py' : 'json'];
vscode.workspace.fs = vscode.workspace.fs ?? {};
vscode.workspace.fs.readFile =
    async (kind: string) => new TextEncoder().encode(files[kind]);

async function modernize(option: string) {
    const calls: any[] = [];
    const context = new CommandContext({
        baseUrl: 'http://mock.invalid',
        createRun: async (run: any) => {
            calls.push(['create', run]);
            return { id: 7, status: 'pending', progress: null };
        },
        reverify: async (id: number, sha: string) => {
            calls.push(['reverify', id, sha]);
        },
        getRun: async () => ({ id: 7, status: 'completed' })
    } as any, {} as any, { refreshOpenDocuments() {} } as any, {} as any);
    context.refresh = async () => {};
    registerModernize(context, {} as any);
    script([], [{ label: option }]);
    vscode.window.showInputBox = async () => 'FEE';
    // Not a local file, so nothing is paired.
    await commandFor('verishift.modernize')(
        { scheme: 'untitled', path: '/FEE.cbl' });
    return calls;
}

test('supplied Python is sent with the run and then verified', async () => {
    const [create, reverify] = await modernize('Verify my own Python');

    assert.equal(create[1].python_source, 'print(1)\n');
    assert.equal(create[1].test_cases.length, 1);
    assert.deepEqual(reverify.slice(0, 2), ['reverify', 7]);
    assert.match(reverify[2], /^[0-9a-f]{64}$/);
});

test('without supplied Python the backend translates', async () => {
    const calls = await modernize('Choose a test suite (.json)');

    assert.equal(calls.length, 1);
    assert.equal(calls[0][1].python_source, undefined);
});
