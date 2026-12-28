// The backend is MOCKED here; the application is the SAMPLE.
import assert from 'node:assert/strict';
import * as path from 'node:path';
import { test } from 'node:test';
import { fromFolder } from '../services/discovery';
import { buildGraph } from '../services/jobGraph';
import { runReport, submit, uploadFiles, waitForRun } from '../services/workflow';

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
