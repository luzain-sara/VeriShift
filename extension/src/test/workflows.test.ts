// All run data here is MOCK DATA in the shape of the backend models.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError } from '../api/request';
import { candidateSha } from '../services/candidate';
import { EvidenceView, RunProgress, VerificationRun } from '../models/run';
import { isActive, watchRun } from '../services/runWatcher';
import { parseTestSuite } from '../services/testSuite';
import { evidenceMarkdown } from '../views/evidenceReport';

test('a test suite is a list of cases with ids, with or without a BOM', () => {
    assert.equal(parseTestSuite('\uFEFF[{"id":"A","stdin":"1"}]')[0].id, 'A');
    assert.throws(() => parseTestSuite('nope'), /not valid JSON/);
    assert.throws(() => parseTestSuite('{"tests":[]}'), /must be a JSON list/);
    assert.throws(() => parseTestSuite('[]'), /at least one/);
    assert.throws(() => parseTestSuite('[{"id":"A"},{}]'), /Test case 2/);
});

test('only running and queued runs are active', () => {
    assert.ok(isActive({ status: 'running' }));
    assert.ok(isActive({ status: 'pending', progress: { stage: 'queued' } }));
    assert.ok(!isActive({ status: 'pending', progress: null }));
    assert.ok(!isActive({ status: 'failed' }));
});

function watcher(answers: (RunProgress | Error)[], cancelAfter = 100) {
    const seen: string[] = [];
    let calls = 0;
    const done = watchRun({
        getProgress: async () => {
            const answer = answers[calls++];
            if (answer instanceof Error) { throw answer; }
            return answer;
        },
        onProgress: (p) => seen.push(p.status),
        isCancelled: () => calls >= cancelAfter,
        wait: async () => undefined
    });
    return { done, seen };
}
const running: RunProgress = { status: 'running' };
const offline = new ApiError('offline', 'down');

test('watching ends with the final status and survives a short outage', async () => {
    const { done, seen } = watcher(
        [running, offline, offline, running, { status: 'completed' }]);
    assert.equal(await done, 'completed');
    assert.deepEqual(seen, ['running', 'running']);
});

test('watching gives up after three failures in a row', async () => {
    await assert.rejects(watcher([offline, offline, offline]).done, /down/);
});

test('watching does not retry an HTTP error', async () => {
    await assert.rejects(
        watcher([new ApiError('http', 'gone', 404), running]).done, /gone/);
});

test('watching can be cancelled', async () => {
    assert.equal(await watcher([running, running], 2).done, undefined);
});

const run: VerificationRun = {
    id: 3, name: '<b>[x](command:evil)', status: 'completed', created_at: '',
    cobol_source: 'x', python_source: 'y',
    business_rules: [{ id: 'R1', description: 'Rule', cobol_lines: [2, 4] }]
};
const view: EvidenceView = {
    stale: false, stale_reasons: [], verification: null, mutation: null,
    evidence: {
        schema_version: '1',
        verification: {
            schema_version: '1', execution_mode: 'mock',
            total: 1, matched: 0, mismatched: 1, errored: 0,
            cases: [{
                test_case_id: 'T1', origin: 'initial', verdict: 'mismatch',
                diffs: [{
                    channel: 'stdout', line: 1,
                    expected: '``` 1.00', actual: '2.00'
                }],
                cobol: { stderr: '' }, python: { stderr: '' }
            }]
        },
        mutation: null, generated_tests: [], unsupported_constructs: [],
        limitations: ['Input-suite SHA256: abc', 'Only one test.']
    }
};

test('the evidence page shows differences, rules and reviews safely', () => {
    const page = evidenceMarkdown(run, view, [{
        reviewer: 'V', decision: 'reject', comment: 'wrong', created_at: 'now'
    }]);

    assert.match(page, /\*\*Mock result\.\*\*/);
    assert.match(page, /MOCK\\: 0\/1 matched/);
    assert.match(page, /COBOL: {2}``` 1\.00\nPython: 2\.00/);
    assert.match(page, /^````text$/m); // longer than the fence in the output
    assert.match(page, /COBOL lines 2\\-4/);
    assert.match(page, /\*\*reject\*\* by V, now: wrong/);
    assert.match(page, /Only one test/);
    assert.doesNotMatch(page, /SHA256/);
    assert.ok(!page.includes('<b>') && !page.includes('](command:'));
});

test('a run without results still gets a page, without invented sections', () => {
    const page = evidenceMarkdown(run,
        { ...view, evidence: null }, []);
    assert.match(page, /Verification:\*\* not run yet/);
    assert.doesNotMatch(page, /## Test cases|## Review history/);
});

test('a candidate is identified as the backend does it', () => {
    assert.equal(candidateSha('abc'),
        'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
    assert.equal(candidateSha(null), undefined);
});
