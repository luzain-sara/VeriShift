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

test('a workflow the backend cannot run is not run, and says why', async () => {
    const api = {
        list: async () => [],
        create: async () => ({ id: 1 }),
        importFiles: async () => ({ snapshot: { id: 2 } }),
        workflow: async () => ({
            supported: false, plan: null,
            issues: [{ message: 'IF is not supported', path: 'jcl/A.jcl', line: 3 }]
        })
    } as any;

    await assert.rejects(submit(api, 'x', []), /jcl\/A\.jcl:3 IF is not supported/);
});

test('polling ends with the run, and skipped steps stay skipped', async () => {
    const step = { job: 'V', step: 'TOTAL', program: 'T', state: 'skipped_condition',
        reason: null, rc: null, stdout: '', stderr: '', execution_mode: null, outputs: [] };
    const states = ['queued', 'completed'];
    const run = await waitForRun({
        workflowRun: async () => ({ id: 4, lane: 'original', status: states.shift(),
            environment: 'gnucobol-sandbox', steps: [step], error_code: null,
            candidate_sha256: null })
    } as any, 4, () => {}, () => false, 1);

    assert.match(runReport(run), /V\.TOTAL \(T\): skipped_condition\n/);
    assert.match(runReport(run), /not a z\/OS result/);
});
