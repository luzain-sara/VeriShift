// All data here is MOCK DATA in the shape of the v2 project API.
import './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ProjectsApi } from '../api/projects';
import { ApiError } from '../api/request';
import { Folder, collectSources } from '../services/projectFiles';
import { ProjectFileItem, ProjectsProvider } from '../views/ProjectsProvider';

function folder(files: Record<string, string | Uint8Array>): Folder {
    return {
        list: async (parent) => {
            const prefix = parent ? `${parent}/` : '';
            const names = new Map<string, boolean>();
            for (const path of Object.keys(files)) {
                if (path.startsWith(prefix)) {
                    const [name, ...rest] = path.slice(prefix.length).split('/');
                    names.set(name, rest.length > 0);
                }
            }
            return [...names].map(([name, isFolder]) => ({ name, isFolder }));
        },
        read: async (path) => {
            const value = files[path];
            return typeof value === 'string'
                ? new TextEncoder().encode(value) : value;
        }
    };
}

test('collects programs and copybooks only, with LF line endings', async () => {
    assert.deepEqual(await collectSources(folder({
        'MAIN.CBL': 'a\r\nb', 'copy/R.cpy': 'c', 'notes.txt': 'x',
        'node_modules/D.cbl': 'x', '.git/E.cbl': 'x'
    })), [
        { path: 'MAIN.CBL', content: 'a\nb' },
        { path: 'copy/R.cpy', content: 'c' }
    ]);
});

test('an empty, oversized or non-UTF-8 folder is refused', async () => {
    await assert.rejects(collectSources(folder({ 'a.txt': '' })), /No COBOL/);
    await assert.rejects(collectSources(folder(Object.fromEntries(
        Array.from({ length: 201 }, (_, i) => [`${i}.cbl`, ''])))),
        /more than 200/);
    await assert.rejects(collectSources(folder({
        'a.cbl': new Uint8Array([0xff])
    })), /a\.cbl is not UTF-8/);
});

const answers: Record<string, unknown> = {
    '/api/projects': [{ id: 1, name: 'Loans', description: '' }],
    '/api/projects/1': { snapshots: [{ id: 4 }, { id: 9 }] },
    '/api/projects/1/files?snapshot_id=9': {
        files: [{ path: 'MAIN.cbl', kind: 'program', size_bytes: 1 }]
    }
};

test('a project shows the files of its newest snapshot', async () => {
    const provider = new ProjectsProvider(
        new ProjectsApi(async (path) => answers[path]));
    const [project] = await provider.getChildren();
    const [file] = await provider.getChildren(project);

    assert.ok(file instanceof ProjectFileItem);
    assert.equal(file.snapshotId, 9);
    assert.equal(file.contextValue, 'verishift.program');
});

test('a backend without projects says so', async () => {
    const provider = new ProjectsProvider(new ProjectsApi(async () => {
        throw new ApiError('http', 'The backend returned 404: Not Found', 404);
    }));
    const [item] = await provider.getChildren();
    assert.match(String(item.tooltip), /need the VeriShift v2 backend/);
});
