// All data here is MOCK DATA in the shape of the repair and version routes.
import { commandFor, script } from './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError } from '../api/request';
import { CommandContext } from '../commands/context';
import { registerRepair } from '../commands/repair';
import { candidateSha } from '../services/candidate';
import { originLabel, quotaBlocked, repairFailure } from '../services/provenance';
import { assuranceHtml } from '../views/assurancePage';

const python = 'print(1)\n';
const sha = candidateSha(python)!;
const evidence = (matched: number, stale = false) => ({
    stale, stale_reasons: [], mutation: null, evidence: null,
    verification: {
        schema_version: '1', execution_mode: 'docker',
        total: 2, matched, mismatched: 2 - matched, errored: 0, cases: []
    }
});

/** A backend that records what it was asked to do. */
function backend(over: Record<string, unknown> = {}) {
    const calls: unknown[][] = [];
    const record = (name: string, answer: unknown) => async (...args: unknown[]) => {
        calls.push([name, ...args]);
        return answer;
    };
    const api = {
        getRun: async () => ({ id: 4, name: 'demo', python_source: python, status: 'completed' }),
        getEvidence: async () => evidence(1),
        getRepairs: async () => [],
        proposeRepair: record('propose', {
            id: 7, status: 'proposed', base_sha256: sha, proposed_source: 'print(2)\n',
            proposed_sha256: 'b'.repeat(64), model: 'mock-model', reason: 'r'
        }),
        applyRepair: record('apply', { reverification: 'no_pipeline_registered' }),
        reverify: record('reverify', undefined),
        rejectRepair: record('reject', undefined),
        restoreVersion: record('restore', { reverification: 'queued' }),
        getRuns: async () => [],
        ...over
    } as any;
    const context = new CommandContext(api,
        { refresh: async () => {} } as any, { refreshOpenDocuments() {} } as any,
        { get: () => 'Tester', update: async () => {} } as any);
    registerRepair(context, 1);
    return calls;
}

const names = (calls: unknown[][]) => calls.map((call) => call[0]);
// The reviewer's name comes from an input box.
(require('vscode').window as any).showInputBox = async () => 'Tester';

test('no repair is asked for without an observed, current discrepancy', async () => {
    for (const found of [evidence(2), evidence(1, true)]) {
        const calls = backend({ getEvidence: async () => found });
        const shown = script(['Ask for a repair']);
        await commandFor('verishift.repair')(4);
        assert.deepEqual(calls, []);
        assert.match(shown[0], /no discrepancy/);
    }
});

test('a proposal is applied only when the user says so, for the compared Python', async () => {
    let calls = backend();
    script(['Ask for a repair', undefined]);
    await commandFor('verishift.repair')(4);
    assert.deepEqual(names(calls), ['propose']);

    calls = backend();
    const shown = script(['Ask for a repair', 'Apply and re-verify']);
    await commandFor('verishift.repair')(4);
    assert.deepEqual(calls[0], ['propose', 4, sha]);
    assert.deepEqual(calls[1], ['apply', 4, 7,
        { editor: 'Tester', expected_candidate_sha256: sha, comment: 'Applied in VS Code' }]);
    assert.match(shown[1], /not verified.*mock-model/s);
    // Not queued by the backend, so verification is asked for.
    assert.deepEqual(calls[2], ['reverify', 4, 'b'.repeat(64)]);
});

test('a repair that cannot be re-verified says so', async () => {
    backend({ reverify: async () => { throw new ApiError('http', 'busy', 409); } });
    const shown = script(['Ask for a repair', 'Apply and re-verify']);
    await commandFor('verishift.repair')(4);
    assert.match(shown.at(-1)!, /NOT verified: .*busy/);
});

test('a quota failure says nothing changed', async () => {
    const calls = backend({
        proposeRepair: async () => ({ id: 8, status: 'failed', base_sha256: sha, error_code: 'quota' })
    });
    const shown = script(['Ask for a repair']);
    await commandFor('verishift.repair')(4);
    assert.match(shown[1], /Quota blocked \(quota\).*nothing changed/);
    assert.deepEqual(calls, []);
});

test('a backend without the route is reported, not guessed around', async () => {
    const calls = backend({
        getRepairs: async () => { throw new ApiError('http', 'Not Found', 404); }
    });
    const shown = script([]);
    await commandFor('verishift.repair')(4);
    assert.match(shown[0], /does not support/);
    assert.deepEqual(calls, []);
});

test('an earlier version is restored only after confirmation', async () => {
    const version = (n: number, origin: string) => ({
        version: n, origin, candidate_sha256: String(n).repeat(64),
        created_at: '2026-12-29', python_source: `print(${n})\n`
    });
    const calls = backend({
        getVersions: async () => ({
            current_version: 2, current_candidate_sha256: sha,
            versions: [version(1, 'supplied'), version(2, 'repair')]
        })
    });
    const older = (items: any[]) => items[1];
    script([undefined], [older, 'Restore']);
    await commandFor('verishift.versions')(4);
    assert.deepEqual(calls, []);

    script(['Restore'], [older, 'Restore']);
    await commandFor('verishift.versions')(4);
    assert.deepEqual(calls, [['restore', 4, 1,
        { editor: 'Tester', expected_candidate_sha256: sha }]]);
});

test('provenance and quota wording claim no more than the backend said', () => {
    assert.equal(originLabel('supplied'),
        'supplied by a person or script, not generated by the backend');
    assert.equal(originLabel('something_new'), 'something_new');
    assert.equal(quotaBlocked('RESOURCE_EXHAUSTED'), true);
    assert.equal(quotaBlocked('workflow_queue_full'), false);
    assert.match(repairFailure('invalid_response'), /failed \(invalid_response\)/);
});

test('the panel offers Repair only for an observed difference', () => {
    const run = { id: 4, name: 'demo', status: 'completed', python_source: python } as any;
    const page = (found: unknown) => assuranceHtml(run, found as any, 'n');
    assert.match(page(evidence(1)), /data-action="repair"/);
    assert.doesNotMatch(page(evidence(2)), /data-action="repair"/);
    assert.match(page(evidence(2)), /data-action="versions"/);
});
