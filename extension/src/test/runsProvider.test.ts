import { setSetting } from './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { AddressInfo } from 'node:net';
import { after, before, beforeEach, test } from 'node:test';
import type { ThemeIcon } from 'vscode';
import { VeriShiftApiClient } from '../api/client';
import { VerificationRunsProvider } from '../views/VerificationRunsProvider';

// MOCK DATA: only the fields the view reads.
const mockRun = {
    id: 7, name: 'Loan', status: 'completed', created_at: '2026-01-01T00:00:00Z'
};

let status = 200;
let body: unknown = [];
let requests = 0;
const server = createServer((_req, res) => {
    requests += 1;
    res.statusCode = status;
    res.end(JSON.stringify(body));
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
});

const newProvider = () =>
    new VerificationRunsProvider(new VeriShiftApiClient());

test('shows runs', async () => {
    body = [mockRun];
    const [item] = await newProvider().getChildren();

    assert.equal(item.label, 'Loan');
    assert.equal(item.description, 'completed');
    assert.equal((item.iconPath as ThemeIcon).id, 'check');
});

test('shows the empty state', async () => {
    const [item] = await newProvider().getChildren();
    assert.equal(item.label, 'No verification runs yet');
});

test('shows why loading failed', async () => {
    status = 500;
    body = { detail: 'database is locked' };
    const [item] = await newProvider().getChildren();

    assert.equal(item.label, 'Unable to load verification runs');
    assert.match(String(item.description), /500: database is locked/);
    assert.equal(item.tooltip, item.description);
});

test('JSON that is not a list is an error, not a crash', async () => {
    body = { hello: 'world' };
    const [item] = await newProvider().getChildren();
    assert.match(String(item.description), /did not return a list of runs/);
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
