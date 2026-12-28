// All runs and Python here are MOCK DATA.
import { commandFor, script } from './fakeVscode';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import * as path from 'node:path';
import { test } from 'node:test';
import { ApiError } from '../api/request';
import { CommandContext } from '../commands/context';
import { ProgramPairs } from '../commands/pair';

const vscode = require('vscode');
const shown: any[] = [];
vscode.window.showTextDocument =
    async (uri: any, options: any) => { shown.push([uri, options]); };
vscode.window.setStatusBarMessage = () => {};

function program(folder: string, name: string, extra = '') {
    const file = path.join(folder, `${name}.cbl`);
    writeFileSync(file, `       PROGRAM-ID. ${name}.\n${extra}`);
    return file;
}

function setUp() {
    const folder = mkdtempSync(path.join(tmpdir(), 'verishift-'));
    const runs = new Map<number, any>();
    const saved = new Map<string, unknown>();
    const memory = {
        get: (key: string, fallback: unknown) => saved.get(key) ?? fallback,
        update: async (key: string, value: unknown) => { saved.set(key, value); }
    };
    const context = new CommandContext({
        baseUrl: 'http://mock.invalid',
        getRun: async (id: number) => runs.get(id)
    } as any, {} as any, { refreshOpenDocuments() {} } as any, {} as any);
    const pairs = () => new ProgramPairs(context, memory as any);
    const run = (id: number, python: string | null, createdAt = 'then') => {
        const value = {
            id, created_at: createdAt, status: 'completed',
            python_source: python, cobol_source: 'x'
        };
        runs.set(id, value);
        return value as any;
    };
    return { folder, pairs, run };
}

test('each program opens only its own Python, also after a restart',
    async () => {
        const { folder, pairs, run } = setUp();
        const loan = program(folder, 'LOANINT');
        const post = program(folder, 'ACCTPOST');
        const first = pairs();
        await first.remember(loan, run(1, 'print(1)'));
        await first.remember(post, run(2, 'print(2)'));

        const again = pairs(); // as after reopening VS Code
        shown.length = 0;
        await again.open(loan);

        assert.equal(shown[0][0].fsPath, loan);
        assert.equal(shown[0][1].viewColumn, 1);
        assert.equal(shown[1][0].path, '/candidate/1/loanint.py');
        assert.equal(shown[1][1].viewColumn, 2);
        const found = await again.candidate(post);
        assert.ok('python' in found && found.python === 'print(2)');
    });

test('no Python is shown when it cannot be trusted to match', async () => {
    const { folder, pairs, run } = setUp();
    const loan = program(folder, 'LOANINT', '       COPY RATES.\n');
    writeFileSync(path.join(folder, 'RATES.cpy'), '       01 R PIC 9.\n');
    const store = pairs();
    const reason = async () => {
        const found = await store.candidate(loan);
        return 'reason' in found ? found.reason : '';
    };

    assert.match(await reason(), /not been modernized/);
    await store.remember(loan, run(1, null));
    assert.match(await reason(), /no Python yet/);
    run(1, 'print(1)');
    writeFileSync(path.join(folder, 'RATES.cpy'), '       01 R PIC 99.\n');
    assert.match(await reason(), /changed after run 1/);
    await store.remember(loan, run(1, 'print(1)'));
    run(1, 'print("other")', 'later'); // another run got the same number
    assert.match(await reason(), /not been modernized/);

    shown.length = 0;
    await store.open(loan);
    assert.match(shown[1][0].path, /^\/note\//);
});

test('opening the pair refuses a file that is not COBOL', async () => {
    const messages = script([]);
    const { registerPair } = require('../commands/pair');
    vscode.window.onDidChangeActiveTextEditor = () => ({ dispose() {} });
    const context = new CommandContext({} as any,
        { onDidChangeTreeData: () => ({ dispose() {} }) } as any,
        {} as any, {} as any);
    vscode.window.activeTextEditor = undefined;
    registerPair(context, {} as any);
    await commandFor('verishift.openPair')();
    assert.match(messages.join(), /\.cbl/);
});

test('a project program shows the newest run of that exact file', async () => {
    const runs = [
        [1, 3, 'a/LOANINT.cbl', 'print(1)'],
        [2, 3, 'a/LOANINT.cbl', 'print(2)'],
        [3, 3, 'a/ACCTPOST.cbl', 'print(3)'],
        [4, 9, 'a/LOANINT.cbl', 'print(4)']
    ].map(([id, snapshot_id, module_path, python_source]) => ({
        id, snapshot_id, module_path, python_source,
        project_id: 1, status: 'completed'
    }));
    const context = new CommandContext({ getRuns: async () => runs } as any,
        {} as any, { refreshOpenDocuments() {} } as any, {} as any);
    const pairs = new ProgramPairs(context, {} as any);
    const program = { projectId: 1, snapshotId: 3, path: 'a/LOANINT.cbl' };

    shown.length = 0;
    await pairs.openProject(program);
    assert.equal(shown[0][0].path, '/project/1/3/a/LOANINT.cbl');
    assert.equal(shown[1][0].path, '/candidate/2/loanint.py');
    const lenses = pairs.provideCodeLenses({ uri: shown[1][0] } as any);
    assert.match(lenses[0].command!.title, /LOANINT\.cbl · run 2/);

    shown.length = 0;
    await pairs.openProject({ ...program, path: 'a/INTPOST.cbl' });
    assert.match(shown[1][0].path, /^\/note\/intpost/);
    const [button] = pairs.provideCodeLenses({ uri: shown[1][0] } as any);
    assert.equal(button.command!.command, 'verishift.modernizeModule');
});

function engine(available: boolean, drops = 0) {
    const folder = mkdtempSync(path.join(tmpdir(), 'verishift-'));
    const calls: string[] = [];
    const saved = new Map<string, unknown>();
    let python: string | null = null;
    const answer = () => ({
        id: 9, created_at: 'now', status: 'pending', python_source: python
    });
    const context = new CommandContext({
        baseUrl: 'http://mock.invalid',
        getHealth: async () => ({ translation: { available } }),
        createRun: async () => { calls.push('create'); return answer(); },
        translate: async () => { calls.push('translate'); },
        getRun: async () => {
            if (drops-- > 0) {
                throw new ApiError('offline', 'Cannot reach the backend.');
            }
            const run = answer();
            python = 'print("generated")'; // ready on the next look
            return run;
        }
    } as any, {} as any, { refreshOpenDocuments() {} } as any, {} as any);
    context.refresh = async () => {};
    const pairs = new ProgramPairs(context, {
        get: (k: string, f: unknown) => saved.get(k) ?? f,
        update: async (k: string, v: unknown) => { saved.set(k, v); }
    } as any, 1);
    vscode.window.activeTextEditor = undefined;
    vscode.workspace.isTrusted = true;
    return { loan: program(folder, 'LOANINT'), pairs, calls };
}

test('a new program is generated once and its Python opens', async () => {
    const { loan, pairs, calls } = engine(true);
    script([]);
    shown.length = 0;

    await pairs.open(loan);
    assert.match(shown[1][0].query, /Generating loanint\.py/);
    assert.equal(shown.at(-1)[0].path, '/candidate/9/loanint.py');

    await pairs.open(loan);
    assert.deepEqual(calls, ['create', 'translate']);
});

test('a dropped connection does not lose the Python being generated', async () => {
    const { loan, pairs, calls } = engine(true, 2);
    script([]);
    shown.length = 0;

    await pairs.open(loan);

    assert.equal(shown.at(-1)[0].path, '/candidate/9/loanint.py');
    assert.deepEqual(calls, ['create', 'translate']);
});

test('without a translator nothing is sent and the blocker is shown',
    async () => {
        const { loan, pairs, calls } = engine(false);
        shown.length = 0;

        await pairs.open(loan);

        assert.match(shown[1][0].query, /GEMINI_API_KEY/);
        assert.deepEqual(calls, []);
    });

test('a file opens its pair again after everything was closed', () => {
    const { registerPair } = require('../commands/pair');
    let activated = (_editor: unknown) => {};
    vscode.window.onDidChangeActiveTextEditor = (listener: any) => {
        activated = listener;
        return { dispose() {} };
    };
    const opened: string[] = [];
    registerPair(
        new CommandContext({} as any,
            { onDidChangeTreeData: () => ({ dispose() {} }) } as any,
            {} as any, {} as any),
        { open: async (file: string) => { opened.push(file); } });
    const cobol = {
        document: { uri: { scheme: 'file', fsPath: 'a.cbl', path: '/a.cbl' } }
    };

    activated(cobol);
    activated({ document: { uri: { scheme: 'verishift', path: '/note/a' } } });
    activated(cobol);
    assert.equal(opened.length, 1);

    activated(undefined);
    activated(cobol);
    assert.equal(opened.length, 2);
});

test('right-click actions use the run made from that file', async () => {
    const { registerPair } = require('../commands/pair');
    vscode.window.onDidChangeActiveTextEditor = () => ({ dispose() {} });
    const ran: unknown[] = [];
    vscode.commands.executeCommand = async (...args: unknown[]) => { ran.push(args); };
    const file = (fsPath: string) =>
        Object.assign(new vscode.Uri(), { scheme: 'file', fsPath });
    registerPair(
        new CommandContext({} as any,
            { onDidChangeTreeData: () => ({ dispose() {} }) } as any,
            {} as any, {} as any),
        { linkedRun: (file: string) => file.endsWith('a.cbl') ? 7 : undefined });
    const messages = script([]);

    await commandFor('verishift.fileEvidence')(file('/x/a.cbl'));
    await commandFor('verishift.fileCompare')(file('/x/b.cbl'));

    assert.deepEqual(ran, [['verishift.viewEvidence', 7]]);
    assert.match(messages.join(), /b\.cbl has not been modernized/);
});
