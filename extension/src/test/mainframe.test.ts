// All data here is MOCK DATA in the shape of the mainframe routes.
import { commandFor, script } from './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DeploymentsApi } from '../api/deployments';
import { ProjectsApi } from '../api/projects';
import { ApiError } from '../api/request';
import { CommandContext } from '../commands/context';
import { registerMainframe } from '../commands/mainframe';
import { MainframeProvider, MainframeViews } from '../views/MainframeProvider';

const status = {
    configured: true, host: 'mock.invalid',
    allowed_datasets: ['MOCK.**'], problem: null
};

function setUp(answers: Record<string, unknown>) {
    const asked: { path: string; body?: unknown }[] = [];
    const send = async (path: string, body?: unknown) => {
        asked.push({ path, body });
        if (path in answers) {
            return answers[path];
        }
        throw new ApiError('http', 'The backend returned 404: Not Found', 404);
    };
    const projects = new ProjectsApi(send);
    const views = new MainframeViews(projects, new DeploymentsApi(send));
    return { views, projects, asked };
}

const labels = (items: { label?: unknown }[]) => items.map((i) => i.label);

/** The rows under the mainframe's own row. */
async function contents(view: MainframeProvider) {
    const [profile] = await view.getChildren();
    return view.getChildren(profile);
}

test('a configured mainframe is not shown as connected', async () => {
    const { views, asked } = setUp({ '/api/mainframe/status': status });
    const [profile] = await views.datasets.getChildren();

    assert.equal(profile.label, 'mock.invalid');
    assert.equal(profile.description, 'configured, not tested');
    // Showing the top row must not contact the mainframe.
    assert.deepEqual(asked.map((a) => a.path), ['/api/mainframe/status']);

    views.showSignedIn('mock.invalid');
    const [signedIn] = await views.jobs.getChildren();
    assert.match(String(signedIn.description), /^signed in at /);

    views.refresh();
    const [again] = await views.uss.getChildren();
    assert.equal(again.description, 'configured, not tested');
});

test('datasets open to their members, and a cut list says so', async () => {
    const { views } = setUp({
        '/api/mainframe/status': status,
        '/api/mainframe/datasets': { datasets: ['MOCK.CBL'], truncated: false },
        '/api/mainframe/datasets/MOCK.CBL/members':
            { members: ['LOANFEE'], truncated: true }
    });
    const [dataset] = await contents(views.datasets);

    assert.deepEqual(labels(await views.datasets.getChildren(dataset)),
        ['LOANFEE', 'List cut off, there may be more']);
});

test('USS folders are browsed from the configured root', async () => {
    const { views } = setUp({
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
    const [folder, file] = await contents(views.uss);

    assert.equal(file.description, '12 bytes');
    assert.deepEqual(labels(await views.uss.getChildren(folder)),
        ['Empty folder']);
});

test('a job expands to its report and output files', async () => {
    const { views } = setUp({
        '/api/mainframe/status': status,
        '/api/mainframe/jobs': [{
            id: 3, jobname: 'VS00003', jobid: 'JOB00001', status: 'finished',
            retcode: 'CC 0000', parity: null,
            spool: [{ stepname: 'JES2', ddname: 'JESMSGLG', content: 'MOCK' }]
        }]
    });
    const [job] = await contents(views.jobs);

    assert.equal(job.label, 'VS00003(JOB00001) - FINISHED');
    assert.deepEqual(labels(await views.jobs.getChildren(job)),
        ['Job report', 'JES2:JESMSGLG']);
});

test('opening a member imports it into the preview project', async () => {
    const { views, projects, asked } = setUp({
        '/api/projects': [{ id: 7, name: 'Mainframe preview' }],
        '/api/projects/7/import-zosmf': { snapshot: { id: 2 }, files: [] }
    });
    const opened: unknown[] = [];
    registerMainframe(
        new CommandContext(
            { projects } as any, {} as any,
            { openProjectFile: async (...a: unknown[]) => { opened.push(a); } } as any,
            {} as any),
        { refresh() {} } as any,
        views);
    script([]);
    await commandFor('verishift.openMember')('MOCK.APP.CPY', 'LOANREC');

    assert.deepEqual(asked.at(-1)?.body, { sources: [
        { dataset: 'MOCK.APP.CPY', members: ['LOANREC'], kind: 'copybook' }] });
    assert.deepEqual(opened, [[7, 2, 'MOCK.APP.CPY/LOANREC.cpy']]);
});

test('missing support and failures are explained in the tree', async () => {
    const none = setUp({}).views;
    assert.deepEqual(labels(await none.datasets.getChildren()),
        ['No mainframe support']);

    const off = setUp({
        '/api/mainframe/status':
            { ...status, configured: false, problem: 'MOCK: no profile' }
    }).views;
    const [item] = await off.datasets.getChildren();
    assert.equal(item.label, 'Not configured');
    assert.equal(item.description, 'MOCK: no profile');

    // A backend without the USS routes keeps the datasets working.
    const older = setUp({ '/api/mainframe/status': status }).views;
    assert.deepEqual(labels(await contents(older.uss)),
        ['USS browsing not available']);
    assert.deepEqual(labels(await contents(older.datasets)),
        ['Backend error 404']);
});
