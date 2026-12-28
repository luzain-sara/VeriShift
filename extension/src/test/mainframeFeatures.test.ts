// All data here is MOCK DATA in the shape of the mainframe routes.
import { commandFor, dialog, offered, script } from './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, readdirSync } from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { test } from 'node:test';
import { ProjectsApi } from '../api/projects';
import { ProjectItem } from '../views/ProjectsProvider';
import { CommandContext } from '../commands/context';
import { registerMainframe } from '../commands/mainframe';
import { MAX_SELECTED, chooseMembers } from '../commands/pickMembers';
import { fromMainframe } from '../services/discovery';
import { memberPath, saveMember } from '../services/memberFile';
import { submit } from '../services/workflow';
import { MainframeViews } from '../views/MainframeProvider';

const temporary = () => mkdtempSync(path.join(os.tmpdir(), 'verishift-'));
const names = (count: number) => Array.from({ length: count }, (_, i) => `M${i}`);

/** A backend with the given datasets; records every route asked for. */
function backend(answers: Record<string, unknown>) {
    const asked: string[] = [];
    const api = new ProjectsApi(async (route) => {
        asked.push(route);
        if (route in answers) {
            return answers[route];
        }
        throw new Error('not authorized');
    });
    return { api, asked };
}

const datasets = (list: string[], details?: unknown[]) =>
    ({ datasets: list, truncated: false, ...(details ? { details } : {}) });
const members = (list: string[]) => ({ members: list, truncated: false });
const route = (name: string) => `/api/mainframe/datasets/${name}/members`;
const all = (items: unknown[]) => items;

test('only the chosen libraries are listed and the chosen members read', async () => {
    const { api, asked } = backend({
        '/api/mainframe/datasets': datasets(['X.JCL', 'X.CBL', 'X.OTHER.JCL', 'X.DATA']),
        [route('X.JCL')]: members(['J1', 'J2']),
        [`${route('X.JCL')}/J2`]: { content: '//J2 JOB\n//S EXEC PGM=P\n' }
    });
    script([], [
        (items: any[]) => items.filter((item) => item.label === 'X.JCL'),
        (items: any[]) => items.filter((item) => item.member === 'J2')
    ]);

    const chosen = (await chooseMembers(api))!;
    const { resources } = await fromMainframe(api, undefined, undefined, chosen.members);

    assert.deepEqual(offered[0].map((item) => item.label),
        ['X.JCL', 'X.CBL', 'X.OTHER.JCL']); // no data library, nothing preselected
    assert.ok(!offered[1].some((item) => item.picked));
    assert.deepEqual(resources.map((item) => item.location), ['X.JCL(J2)']);
    assert.deepEqual(asked, ['/api/mainframe/datasets', route('X.JCL'),
        `${route('X.JCL')}/J2`]);
});

test(`${MAX_SELECTED} members are accepted`, async () => {
    const { api } = backend({
        '/api/mainframe/datasets': datasets(['X.CBL']),
        [route('X.CBL')]: members(names(MAX_SELECTED))
    });
    const shown = script([], [all, all]);
    assert.equal((await chooseMembers(api))!.members.length, MAX_SELECTED);
    assert.deepEqual(shown, []);
});

test('more than the limit is refused, and the choice can be repeated', async () => {
    const { api } = backend({
        '/api/mainframe/datasets': datasets(['X.CBL']),
        [route('X.CBL')]: members(names(MAX_SELECTED + 1))
    });
    const shown = script(['Choose again'],
        [all, all, (items: any[]) => items.slice(0, 2)]);
    assert.equal((await chooseMembers(api))!.members.length, 2);
    assert.match(shown[0], /200 members are selected.*at most 199/);

    script([undefined], [all, all]);
    assert.equal(await chooseMembers(api), undefined);
});

test('nothing chosen reads nothing', async () => {
    const { api, asked } = backend({ '/api/mainframe/datasets': datasets(['X.CBL']) });
    script([], [undefined]);
    assert.equal(await chooseMembers(api), undefined);
    assert.deepEqual(asked, ['/api/mainframe/datasets']);
});

test('an application over the limit is not uploaded', async () => {
    const { api, asked } = backend({});
    const files = names(201).map((name) => ({ path: name, content: 'x' }));
    await assert.rejects(submit(api, 'big', files), /201 files; the backend takes 200/);
    assert.deepEqual(asked, []);
});

test('a sequential dataset explains itself and no members are asked for', async () => {
    const { api, asked } = backend({
        '/api/mainframe/status': { configured: true, host: 'mock.invalid', allowed_datasets: [] },
        '/api/mainframe/datasets': datasets(['X.LEDGER', 'X.PROD.CBL'], [
            { name: 'X.LEDGER', dsorg: 'PS', recfm: 'FB', lrecl: '80' },
            { name: 'X.PROD.CBL', dsorg: 'PO-E', recfm: 'FB', lrecl: '80' }
        ]),
        [route('X.PROD.CBL')]: members(['P1'])
    });
    const view = new MainframeViews(api, {} as any).datasets;
    const [profile] = await view.getChildren();
    const rows: any[] = [];
    for (const group of await view.getChildren(profile)) {
        rows.push(...await view.getChildren(group));
    }
    const flat = rows.find((row) => row.label === 'X.LEDGER');
    assert.equal(flat.description, 'PS FB 80');
    assert.equal(flat.load, undefined);
    assert.match(flat.command.arguments[0], /\(FB 80\) is a sequential dataset.*Save to Workspace/);

    const library = rows.find((row) => row.label === 'X.PROD.CBL');
    assert.deepEqual((await view.getChildren(library)).map((row) => row.label), ['P1']);

    script([], [undefined]);
    await chooseMembers(api);
    assert.deepEqual(offered[0].map((item) => item.label), ['X.PROD.CBL']);
    assert.ok(!asked.includes(route('X.LEDGER')));
});

test('without attributes, a failed member list says it may be sequential', async () => {
    const { api } = backend({
        '/api/mainframe/status': { configured: true, host: 'mock.invalid', allowed_datasets: [] },
        '/api/mainframe/datasets': datasets(['X.LEDGER'])
    });
    const view = new MainframeViews(api, {} as any).datasets;
    const [profile] = await view.getChildren();
    const [group] = await view.getChildren(profile);
    const [row] = await view.getChildren(group);
    const [problem] = await view.getChildren(row) as any[];
    assert.equal(problem.label, 'Members not available');
    assert.match(problem.tooltip, /sequential or VSAM/);
});

const reference = { dataset: 'X.CBL', member: 'PROG', host: 'mock.invalid', backend: 'mock' };

test('a saved member keeps its names and says where it came from', async () => {
    const root = temporary();
    const saved = (await saveMember(root, reference, '.cbl', 'ONE\n'))!;

    assert.equal(saved.file, path.join(root, 'X.CBL', 'PROG.cbl'));
    assert.equal(readFileSync(saved.file, 'utf8'), 'ONE\n');
    const source = JSON.parse(readFileSync(`${saved.file}.source.json`, 'utf8'));
    assert.equal(`${source.dataset}(${source.member})`, 'X.CBL(PROG)');
    assert.equal(source.host, 'mock.invalid');
    assert.equal(source.sha256.length, 64);
});

test('an existing file is never overwritten', async () => {
    const root = temporary();
    const first = (await saveMember(root, reference, '.cbl', 'ONE\n'))!;

    assert.equal((await saveMember(root, reference, '.cbl', 'ONE\n'))!.unchanged, true);
    assert.equal(await saveMember(root, reference, '.cbl', 'TWO\n'), undefined);
    const copy = (await saveMember(root, reference, '.cbl', 'TWO\n', true))!;
    assert.equal(path.basename(copy.file), 'PROG-2.cbl');
    assert.equal(readFileSync(first.file, 'utf8'), 'ONE\n');
});

test('names that are not dataset members are not made into paths', () => {
    assert.throws(() => memberPath('r', '..', 'PROG', '.cbl'));
    assert.throws(() => memberPath('r', 'X/Y', 'PROG', '.cbl'));
    assert.throws(() => memberPath('r', 'X.CBL', '..\\EVIL', '.cbl'));
});

test('Save to Workspace reads the member and asks before keeping a copy', async () => {
    const { api } = backend({
        '/api/mainframe/status': { configured: true, host: 'mock.invalid', allowed_datasets: [] },
        [`${route('X.SOURCE')}/RUNIT`]: { content: '//RUNIT JOB\n' }
    });
    registerMainframe(new CommandContext(
        { projects: api, baseUrl: 'mock' } as any, {} as any, {} as any, {} as any),
        { refresh() {} } as any, {} as any);
    const item = { command: { arguments: ['X.SOURCE', 'RUNIT'] } };
    const root = dialog.folder = temporary();

    let shown = script([]);
    await commandFor('verishift.saveMember')(item);
    assert.match(shown[0], /Saved .*RUNIT\.jcl/); // JCL in a source library
    assert.deepEqual(readdirSync(path.join(root, 'X.SOURCE')),
        ['RUNIT.jcl', 'RUNIT.jcl.source.json']);

    require('node:fs').writeFileSync(path.join(root, 'X.SOURCE', 'RUNIT.jcl'), 'mine');
    shown = script([undefined]);
    await commandFor('verishift.saveMember')(item);
    assert.match(shown[0], /already there with different content/);
    assert.equal(readFileSync(path.join(root, 'X.SOURCE', 'RUNIT.jcl'), 'utf8'), 'mine');
    assert.equal(readdirSync(path.join(root, 'X.SOURCE')).length, 2);
    dialog.folder = undefined;
});

const hash = (...parts: Buffer[]) => require('node:crypto')
    .createHash('sha256').update(Buffer.concat(parts)).digest('hex');
const prefix = (length: number) => Buffer.from([0, 0, 0, length]);
// EBCDIC blanks, a zero byte and a newline byte must all survive.
const record = Buffer.from([0xc1, 0x40, 0x40, 0x00, 0x0a, 0x0c, 0x40, 0x40]);
const content = {
    dataset: 'X.LEDGER', member: null, recfm: 'FB', lrecl: 8, mode: 'record',
    content: Buffer.concat([record, record]).toString('base64'),
    byte_length: 16, sha256: hash(record, record), record_lengths: [8, 8],
    framed_sha256: hash(prefix(8), record, prefix(8), record)
};

test('a sequential dataset is saved byte for byte, or not at all', async () => {
    const at = '/api/mainframe/datasets/X.LEDGER/content?mode=record';
    const answers: Record<string, unknown> = {
        '/api/mainframe/status': { configured: true, host: 'mock.invalid', allowed_datasets: [] },
        [at]: content
    };
    const { api, asked } = backend(answers);
    registerMainframe(new CommandContext(
        { projects: api, baseUrl: 'mock' } as any, {} as any, {} as any, {} as any),
        { refresh() {} } as any, {} as any);
    const item = {
        label: 'X.LEDGER', contextValue: 'verishift.sequentialDataset', description: 'PS FB 8'
    };
    const root = dialog.folder = temporary();

    script([]);
    await commandFor('verishift.saveMember')(item);
    const file = path.join(root, 'X.LEDGER.bin');
    assert.deepEqual(readFileSync(file), Buffer.concat([record, record]));
    const source = JSON.parse(readFileSync(`${file}.source.json`, 'utf8'));
    assert.deepEqual(source.record_lengths, [8, 8]);
    assert.equal(source.content, undefined);
    assert.ok(!asked.some((asked_) => asked_.includes('/members')));

    answers[at] = { ...content, record_lengths: [8, 7] };
    dialog.folder = temporary();
    const shown = script([]);
    await commandFor('verishift.saveMember')(item);
    assert.match(shown[0], /does not match its length or checksum/);
    assert.deepEqual(readdirSync(dialog.folder), []);
    dialog.folder = undefined;
});

test('a data-only import sends kind data and expects no snapshot', async () => {
    const bodies: unknown[] = [];
    const api = new ProjectsApi(async (at, body) => {
        if (at.endsWith('/import-zosmf')) {
            bodies.push(body);
            return {
                snapshot: null, created: true, files: [],
                data_artifacts: [{ byte_length: 560 }]
            };
        }
        return at === '/api/mainframe/status'
            ? { configured: true, host: 'mock.invalid' }
            : datasets(['X.LEDGER'],
                [{ name: 'X.LEDGER', dsorg: 'PS', organization: 'sequential' }]);
    });
    registerMainframe(new CommandContext(
        { projects: api, baseUrl: 'mock' } as any, {} as any, {} as any, {} as any),
        { refresh() {} } as any, {} as any);
    const project = Object.assign(Object.create(ProjectItem.prototype),
        { project: { id: 3, name: 'demo' } });

    const shown = script(['Import'], ['X.LEDGER', 'Import now']);
    await commandFor('verishift.importMainframe')(project);

    assert.deepEqual(bodies, [{ sources: [{ dataset: 'X.LEDGER', kind: 'data' }] }]);
    assert.match(shown[0], /Workflows cannot use it yet/);
    assert.match(shown[1], /1 data artifacts \(560 bytes, not used by workflows yet\)/);
});
