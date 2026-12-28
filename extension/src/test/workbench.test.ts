// All data here is MOCK DATA.
import './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { copyTarget, datasetKind } from '../services/copybooks';
import { DeploymentHistoryProvider } from '../views/DeploymentHistoryProvider';

test('a COPY line names its copybook; comments do not', () => {
    assert.equal(copyTarget('           COPY TXN-RECORD.'), 'TXN-RECORD');
    assert.equal(copyTarget("       copy 'LOANREC'."), 'LOANREC');
    assert.equal(copyTarget('      * COPY OLD.'), undefined);
    assert.equal(copyTarget('           MOVE A TO B *> COPY C'), undefined);
    assert.equal(copyTarget('           MOVE WS-COPY TO B.'), undefined);
});

test('datasets are grouped by their last qualifier', () => {
    assert.deepEqual(['A.CBL', 'A.CPY', 'A.JCL', 'A.DATA'].map(datasetKind),
        ['program', 'copybook', 'jcl', 'other']);
});

test('history lists the deployments of recent runs, newest first', async () => {
    const view = new DeploymentHistoryProvider({
        getRuns: async () => [{ id: 1 }, { id: 2 }],
        deployments: { forRun: async (run: number) => [{
            id: run, run_id: run, status: 'deployed', current: true,
            directory: '/u/mock'
        }] }
    } as any);

    assert.deepEqual((await view.getChildren()).map((i) => i.label),
        ['Deployment 2 (run 2)', 'Deployment 1 (run 1)']);
});
