// All data here is MOCK DATA in the shape of the backend models.
import { commandFor, editor, script } from './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError } from '../api/request';
import { CommandContext } from '../commands/context';
import { registerReview } from '../commands/review';
import { candidateSha } from '../services/candidate';

function setUp(reverify?: Error, acceptance?: object) {
    const calls: unknown[] = [];
    const run = { id: 1, name: 'MOCK', status: 'completed', python_source: 'x' };
    const context = new CommandContext(
        {
            baseUrl: 'http://mock.invalid',
            getRun: async () => run,
            editCandidate: async () => {
                calls.push('edited');
                return { run, reverification: 'no_pipeline_registered' };
            },
            getEvidence: async () => ({
                acceptance,
                evidence: null, verification: null, mutation: null,
                stale: false, stale_reasons: [],
                trust: {
                    server_generated: true, approval_eligible: true,
                    approval_blockers: [], evidence_revision: 'seen-1'
                }
            }),
            addReview: async (_id: number, review: unknown) => {
                calls.push(review);
            },
            reverify: async (id: number, sha: string) => {
                if (reverify) { throw reverify; }
                calls.push({ reverify: id, sha });
            }
        } as any,
        { refresh: async () => {} } as any,
        { refreshOpenDocuments() {} } as any,
        {} as any);
    context.pickRunId = async () => 1;
    context.askReviewer = async () => 'Mock';
    context.followIfActive = () => true;
    registerReview(context, { get: () => [], update: async () => {} } as any);
    return calls;
}

test('accepting names the candidate and the evidence that were shown', async () => {
    const calls = setUp();
    script(['Accept']);
    await commandFor('verishift.accept')();

    assert.deepEqual(calls, [{
        reviewer: 'Mock', decision: 'approve', comment: '',
        expected_candidate_sha256: candidateSha('x'),
        expected_evidence_revision: 'seen-1'
    }]);
});

test('verification is re-run only after confirming', async () => {
    const calls = setUp();
    script([undefined]);
    await commandFor('verishift.rerun')();
    assert.deepEqual(calls, []);

    script(['Re-run']);
    await commandFor('verishift.rerun')();
    assert.deepEqual(calls, [{ reverify: 1, sha: candidateSha('x') }]);
});

test('a backend that cannot re-run says so', async () => {
    setUp(new ApiError('http', 'The backend returned 404: Not Found', 404));
    const messages = script(['Re-run']);
    await commandFor('verishift.rerun')();
    assert.match(messages.join('\n'), /cannot re-run verification/);
});

async function submitEdit() {
    await commandFor('verishift.editPython')();
    editor.text = 'y';
    await commandFor('verishift.submitPython')();
}

test('an edit that is not queued is re-verified explicitly', async () => {
    const calls = setUp();
    script(['Replace']);
    await submitEdit();
    assert.deepEqual(calls, ['edited', { reverify: 1, sha: candidateSha('y') }]);
});

test('if it cannot be re-verified, it is reported as not verified', async () => {
    setUp(new ApiError('http', 'MOCK: no worker', 503));
    const messages = script(['Replace']);
    await submitEdit();
    assert.match(messages.join('\n'), /NOT verified: MOCK: no worker/);
});

test('verified acceptance is claimed only when the backend says so', async () => {
    for (const [verified, expected] of [
        [true, /verified acceptance recorded/],
        [false, /NOT a verified acceptance/]
    ] as const) {
        setUp(undefined, {
            verification_state: verified ? 'verified' : 'mock',
            human_decision: 'approve', verified_acceptance: verified
        });
        const messages = script(['Accept']);
        await commandFor('verishift.accept')();
        assert.match(messages.join('\n'), expected);
    }
});
