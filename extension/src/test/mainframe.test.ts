// All data here is MOCK DATA in the shape of the mainframe routes.
import './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ProjectsApi } from '../api/projects';
import { ApiError } from '../api/request';
import { MainframeProvider } from '../views/MainframeProvider';

const status = {
    configured: true, host: 'mock.invalid',
    allowed_datasets: ['MOCK.**'], problem: null
};

function provider(answers: Record<string, unknown>) {
    const asked: string[] = [];
    const tree = new MainframeProvider(new ProjectsApi(async (path) => {
        asked.push(path);
        if (path in answers) {
            return answers[path];
        }
        throw new ApiError('http', 'The backend returned 404: Not Found', 404);
    }));
    return { tree, asked };
}

const labels = (items: { label?: unknown }[]) => items.map((i) => i.label);

test('a configured mainframe is not shown as connected', async () => {
    const { tree, asked } = provider({ '/api/mainframe/status': status });
    const [connection, ...folders] = await tree.getChildren();

    assert.equal(connection.description, 'configured, not tested');
    assert.deepEqual(labels(folders), ['Datasets', 'USS files']);
    // Opening the view must not contact the mainframe.
    assert.deepEqual(asked, ['/api/mainframe/status']);

    tree.showSignedIn('mock.invalid');
    const [signedIn] = await tree.getChildren();
    assert.match(String(signedIn.description), /^signed in at /);

    tree.refresh();
    const [again] = await tree.getChildren();
    assert.equal(again.description, 'configured, not tested');
});

test('datasets open to their members, and a cut list says so', async () => {
    const { tree } = provider({
        '/api/mainframe/status': status,
        '/api/mainframe/datasets': { datasets: ['MOCK.CBL'], truncated: false },
        '/api/mainframe/datasets/MOCK.CBL/members':
            { members: ['LOANFEE'], truncated: true }
    });
    const [, datasets] = await tree.getChildren();
    const [dataset] = await tree.getChildren(datasets);

    assert.deepEqual(labels(await tree.getChildren(dataset)),
        ['LOANFEE', 'List cut off, there may be more']);
});

test('USS folders are browsed from the configured root', async () => {
    const { tree } = provider({
        '/api/mainframe/status': status,
        '/api/mainframe/capabilities': { uss_root: '/u/mock', problem: null },
        '/api/mainframe/uss?path=%2Fu%2Fmock': {
            entries: [
                { name: 'run1', type: 'directory', size: 0 },
                { name: 'a.py', type: 'file', size: 12 }
            ],
            truncated: false
        },
        '/api/mainframe/uss?path=%2Fu%2Fmock%2Frun1':
            { entries: [], truncated: false }
    });
    const [, , uss] = await tree.getChildren();
    const [folder, file] = await tree.getChildren(uss);

    assert.equal(file.description, '12 bytes');
    assert.deepEqual(labels(await tree.getChildren(folder)), ['Empty folder']);
});

test('missing support and failures are explained in the tree', async () => {
    const none = provider({}).tree;
    assert.deepEqual(labels(await none.getChildren()),
        ['No mainframe support']);

    const off = provider({
        '/api/mainframe/status':
            { ...status, configured: false, problem: 'MOCK: no profile' }
    }).tree;
    const [item] = await off.getChildren();
    assert.equal(item.label, 'Not configured');
    assert.equal(item.description, 'MOCK: no profile');

    // A backend without the USS routes keeps the datasets working.
    const older = provider({ '/api/mainframe/status': status }).tree;
    const [, datasets, uss] = await older.getChildren();
    assert.deepEqual(labels(await older.getChildren(uss)),
        ['USS browsing not available']);
    assert.deepEqual(labels(await older.getChildren(datasets)),
        ['Backend error 404']);
});
