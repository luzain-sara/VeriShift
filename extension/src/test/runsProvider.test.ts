import { setSetting } from './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { AddressInfo } from 'node:net';
import { after, before, beforeEach, test } from 'node:test';
import type { ThemeIcon, Uri } from 'vscode';
import { VeriShiftApiClient } from '../api/client';
import { RunSourceProvider } from '../views/RunSourceProvider';
import { VerificationRunsProvider } from '../views/VerificationRunsProvider';

// MOCK DATA: only the fields the view reads.
const mockRun = {
    id: 7, name: 'Loan', status: 'completed', created_at: '2026-01-01T00:00:00Z',
    cobol_source: 'STOP RUN.', python_source: null
};

let status = 200;
let body: unknown = [];
let requests = 0;
let routes: Record<string, unknown> = {};
const server = createServer((req, res) => {
    requests += 1;
    res.statusCode = status;
    res.end(JSON.stringify(routes[req.url ?? ''] ?? body));
});

before(async () => {
    await new Promise<void>((done) => server.listen(0, '127.0.0.1', done));
    const { port } = server.address() as AddressInfo;
    // The trailing slash checks that the client removes it.
    setSetting('verishift.apiBaseUrl', `http://127.0.0.1:${port}/`);
});
after(() => {
    server.closeAllConnections();
    server.close();
});
beforeEach(() => {
    status = 200;
    body = [];
    requests = 0;
    routes = {};
});

const newProvider = () =>
    new VerificationRunsProvider(new VeriShiftApiClient());

test('shows runs', async () => {
    body = [mockRun];
    const [item] = await newProvider().getChildren();

    assert.equal(item.label, 'Loan');
    assert.equal(item.description, 'completed');
    assert.equal((item.iconPath as ThemeIcon).id, 'circle-filled');
});

test('shows the empty state', async () => {
    const [item] = await newProvider().getChildren();
    assert.equal(item.label, 'No verification runs yet');
});

test('shows why loading failed', async () => {
    status = 500;
    body = { detail: 'database is locked' };
    const [item] = await newProvider().getChildren();

    assert.equal(item.label, 'Backend error 500');
    assert.match(String(item.tooltip), /500: database is locked/);
});

test('JSON that is not a list is an error, not a crash', async () => {
    body = { hello: 'world' };
    const [item] = await newProvider().getChildren();
    assert.equal(item.label, 'Unexpected backend response');
    assert.match(String(item.tooltip), /did not return a list of runs/);
});

test('refresh reports failure, then recovery, and redraws', async () => {
    const provider = newProvider();
    let redraws = 0;
    provider.onDidChangeTreeData(() => { redraws += 1; });

    status = 503;
    assert.equal((await provider.refresh()).ok, false);

    status = 200;
    body = [mockRun];
    assert.equal((await provider.refresh()).ok, true);

    assert.equal((await provider.getChildren())[0].label, 'Loan');
    assert.equal(redraws, 2);
    assert.equal(requests, 2, 'the view reuses the result of the refresh');
});

const noEvidence = {
    evidence: null, verification: null, mutation: null,
    stale: false, stale_reasons: []
};

test('expanding a run shows its details and links the source', async () => {
    routes = {
        '/api/runs': [mockRun],
        '/api/runs/7': mockRun,
        '/api/runs/7/evidence': noEvidence
    };
    const provider = newProvider();
    const [run] = await provider.getChildren();
    const details = await provider.getChildren(run);

    assert.deepEqual(details.map((item) => item.label), [
        'Progress', 'COBOL source', 'Generated Python',
        'Verification', 'Mutation testing'
    ]);
    assert.deepEqual(details[1].command?.arguments, [7, 'cobol']);
    assert.equal(details[2].command, undefined);
    assert.deepEqual(await provider.getChildren(details[0]), []);
});

test('a run that cannot be loaded shows the reason under it', async () => {
    body = [mockRun];
    const provider = newProvider();
    const [run] = await provider.getChildren();

    status = 404;
    body = { detail: 'run not found' };
    const [item] = await provider.getChildren(run);
    assert.equal(item.label, 'Backend error 404');
    assert.match(String(item.tooltip), /run not found/);
});

test('source documents hold the text of the run', async () => {
    routes = { '/api/runs/7': mockRun };
    const provider = new RunSourceProvider(new VeriShiftApiClient());
    const read = (path: string) =>
        provider.provideTextDocumentContent({ path } as Uri);

    assert.equal(await read('/run-7.cbl'), 'STOP RUN.');
    await assert.rejects(read('/run-7.py'), /no Python candidate yet/);
    await assert.rejects(read('/other.txt'), /Unknown VeriShift document/);
});
