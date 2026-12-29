// The backend is MOCKED here; the application is the SAMPLE.
import assert from 'node:assert/strict';
import * as path from 'node:path';
import { test } from 'node:test';
import { fromFolder } from '../services/discovery';
import { buildGraph } from '../services/jobGraph';
import { ApiError } from '../api/request';
import {
    runFailure, runReport, storedCandidate, submit, uploadFiles, waitForRun
} from '../services/workflow';

test('the upload is the snapshot, the inputs and the manifest', () => {
    const resources = fromFolder(path.join(__dirname, '../../samples/bank-batch'));
    const files = uploadFiles(buildGraph(resources), resources, 'sample');

    assert.equal(files.length, 10); // 3 JCL, 3 COBOL, 2 copybooks, 1 input, manifest
    assert.ok(files.some((f) => f.path === 'data/DEMO.BANK.CUSTOMER.txt'));
    assert.ok(!files.some((f) => f.path.startsWith('expected')));
});

test('the same files upload identically, so stored Python is found', async () => {
    const resources = fromFolder(path.join(__dirname, '..', '..', 'samples', 'bank-batch'));
    const upload = () => uploadFiles(buildGraph(resources), resources, 'sample');
    const first = upload();
    await new Promise((done) => setTimeout(done, 5));
    assert.deepEqual(upload(), first);
});

test('watching a run that never finishes stops at the time limit', async () => {
    const api = { workflowRun: async () => ({ status: 'running' }) };
    const run = await waitForRun(api as any, 1, () => {}, () => false, 1, 20);
    assert.equal(run.status, 'running');
});

test('changed source is a different upload', () => {
    const resources = fromFolder(path.join(__dirname, '..', '..', 'samples', 'bank-batch'));
    const upload = (items: typeof resources) => uploadFiles(buildGraph(items), items, 'sample');
    const changed = resources.map((item) => item.kind === 'cobol'
        ? { ...item, text: item.text + '\n      * changed' } : item);
    assert.notDeepEqual(upload(changed), upload(resources));
});

test('Preview never takes Python made from other files', () => {
    const run = (id: number, snapshot_id: number, has_candidate: boolean) =>
        ({ id, snapshot_id, has_candidate, status: 'completed', side: 'python' as const });
    const runs = [run(4, 2, true), run(3, 1, false), run(2, 1, true), run(1, 1, true)];
    assert.equal(storedCandidate(runs, 1)?.id, 2);
    assert.equal(storedCandidate(runs, 3), undefined);
});

test('a dropped connection does not end the watch, but a lasting one does', async () => {
    let calls = 0;
    const down = new ApiError('offline', 'Cannot reach the backend.');
    const flaky = { workflowRun: async () => {
        if (++calls < 3) { throw down; }
        return { status: 'completed' };
    } };
    const run = await waitForRun(flaky as any, 7, () => {}, () => false, 1);
    assert.equal(run.status, 'completed');
    const dead = { workflowRun: async () => { throw down; } };
    await assert.rejects(
        waitForRun(dead as any, 7, () => {}, () => false, 1), /workflow run 7/);
});

test('a workflow the backend cannot run is not run, and says why', async () => {
    const api = {
        list: async () => [],
        create: async () => ({ id: 1 }),
        importFiles: async () => ({ snapshot: { id: 2 } }),
        workflow: async () => ({
            supported: false, plan: null,
            problems: ['jcl/A.jcl:3 IF is not supported']
        })
    } as any;

    await assert.rejects(submit(api, 'x', []), /jcl\/A\.jcl:3 IF is not supported/);
});

test('polling ends with the run, and skipped steps stay skipped', async () => {
    const step = { job: 'V', step: 'TOTAL', program: 'T', status: 'bypassed',
        state: 'skipped_condition', reason: null, rc: null, stdout: '', stderr: '',
        execution_mode: null, outputs: { TOTOUT: '000000350\n' } };
    const states = ['queued', 'completed'];
    const run = await waitForRun({
        workflowRun: async () => ({ id: 4, side: 'cobol', status: states.shift(),
            environment: 'gnucobol-sandbox', steps: [step], error_code: null,
            candidate_sha256: null })
    } as any, 4, () => {}, () => false, 1);

    assert.match(runReport(run), /V\.TOTAL \(T\): bypassed \/ skipped_condition\n/);
    assert.match(runReport(run), /TOTOUT:\n    000000350/);
    assert.match(runReport(run), /not a z\/OS result/);
});

test('a trailing DOS end-of-file byte is not uploaded', () => {
    const resources = fromFolder(path.join(__dirname, '..', '..', 'samples', 'bank-batch'))
        .map((item) => item.kind === 'jcl' ? { ...item, text: item.text + '\x1a' } : item);
    const files = uploadFiles(buildGraph(resources), resources, 'sample');
    assert.ok(files.every((file) => !file.content.includes('\x1a')));
});

test('Python is only said to be generated when a candidate exists', () => {
    const run = (more: object) => ({
        id: 9, side: 'python', origin: 'generated', status: 'completed', environment: 'sandbox',
        error_code: null, candidate_sha256: null, steps: [], ...more
    }) as any;
    for (const status of ['failed', 'incomplete']) {
        const failed = run({ status, error_code: 'model_quota' });
        assert.doesNotMatch(runReport(failed), /generated by the backend model/);
        assert.match(runReport(failed), new RegExp(`Python: none was produced \\(run ${status}\\)`));
        assert.equal(runFailure(failed),
            `Quota blocked. Workflow run 9 ${status} (model_quota). No Python was produced.`);
    }
    const made = run({ candidate_sha256: 'abc' });
    assert.match(runReport(made), /Python: generated by the backend model\nCandidate: abc/);
    assert.equal(runFailure(made), undefined);
    assert.match(runReport(made), /not compared with the other side/);
    assert.match(runReport(run({ candidate_sha256: 'abc', origin: 'submitted' })),
        /submitted, not generated by the model/);
});
