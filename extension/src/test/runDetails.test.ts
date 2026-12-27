// All reports here are MOCK DATA in the shape of backend/app/reports.py.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { EvidenceView, VerificationRun } from '../models/run';
import { describeRun } from '../views/runDetails';

const run: VerificationRun = {
    id: 1, name: 'Loan', status: 'completed', created_at: '',
    cobol_source: 'x', python_source: 'y',
    test_cases: [{ id: 'A' }, { id: 'B' }]
};
const verification = {
    schema_version: '1', execution_mode: 'docker',
    total: 2, matched: 2, mismatched: 0, errored: 0,
    cases: [{ test_case_id: 'A' }, { test_case_id: 'B' }]
};
const mutation = {
    schema_version: '1', execution_mode: 'docker',
    total: 7, killed: 2, survived: 4, timeout: 0, invalid: 1,
    suspected_equivalent: 0
};
const view: EvidenceView = {
    evidence: null, verification, mutation, stale: false, stale_reasons: []
};

function row(
    label: string,
    runChanges: Partial<VerificationRun> = {},
    viewChanges: Partial<EvidenceView> = {}
) {
    const found = describeRun(
        { ...run, ...runChanges },
        { ...view, ...viewChanges }
    ).find((item) => item.label === label);
    assert.ok(found);
    return found;
}

test('a full match in a completed run passes', () => {
    const result = row('Verification');
    assert.equal(result.description, '2/2 matched');
    assert.equal(result.icon, 'pass');
});

test('differences and errors are counted and shown as an error', () => {
    const result = row('Verification', {}, { verification: {
        ...verification, matched: 0, mismatched: 1, errored: 1
    } });
    assert.equal(result.description, '0/2 matched, 1 differ, 1 not compared');
    assert.equal(result.icon, 'error');
});

test('mock results are labelled and never pass', () => {
    const result = row('Verification', {}, {
        verification: { ...verification, execution_mode: 'mock' }
    });
    assert.match(result.description ?? '', /^MOCK: /);
    assert.equal(result.icon, 'warning');
});

test('test cases missing from the report prevent a pass', () => {
    const result = row('Verification',
        { test_cases: [{ id: 'A' }, { id: 'B' }, { id: 'C' }] });
    assert.equal(result.description, '2/2 matched, 1 not verified yet');
    assert.equal(result.icon, 'warning');
});

test('a failed run does not pass even when every case matched', () => {
    assert.equal(row('Verification', { status: 'failed' }).icon, 'warning');
});

test('out-of-date results are not summarised', () => {
    for (const label of ['Verification', 'Mutation testing']) {
        const result = row(label, {},
            { stale: true, stale_reasons: ['different candidate'] });
        assert.equal(result.description, 'out of date');
        assert.equal(result.tooltip, 'different candidate');
    }
});

test('a running, missing or legacy report gives no verdict', () => {
    assert.equal(row('Verification', { status: 'running' }).description,
        'in progress');
    assert.equal(row('Verification', {}, { verification: null }).description,
        'not run yet');
    assert.equal(row('Verification', {}, { verification: { ok: 1 } })
        .description, 'unknown report format');
});

test('the evidence report wins over the separate reports', () => {
    const result = row('Verification', {}, { evidence: {
        schema_version: '1',
        verification: { ...verification, matched: 1, mismatched: 1 }
    } });
    assert.equal(result.description, '1/2 matched, 1 differ');
});

test('invalid mutants are left out of the mutation result', () => {
    assert.equal(row('Mutation testing').description, '2/6 killed');
});

test('progress shows the stage and the counts', () => {
    const result = row('Progress', { progress: {
        stage: 'mutation_testing', completed: 3, total: 10, message: 'M3'
    } });
    assert.equal(result.description, 'mutation testing (3/10)');
    assert.equal(result.tooltip, 'M3');
});

const execution = {
    status: 'real_sandbox', coverage: 'complete',
    cases_total: 2, cases_executed: 2
} as const;

test('v2: a report where nothing ran is never summarised as a result', () => {
    for (const label of ['Verification', 'Mutation testing']) {
        const result = row(label, {}, { execution: {
            ...execution, status: 'not_run', coverage: 'none',
            cases_executed: 0
        } });
        assert.equal(result.description, 'not executed');
        assert.equal(result.icon, 'warning');
    }
});

test('v2: partial execution cannot pass', () => {
    const result = row('Verification', {}, { execution: {
        ...execution, coverage: 'partial', cases_executed: 1
    } });
    assert.match(result.description ?? '', /only 1\/2 executed$/);
    assert.equal(result.icon, 'warning');
});

test('v2: complete real execution can pass', () => {
    assert.equal(row('Verification', {}, { execution }).icon, 'pass');
});

const trusted = {
    server_generated: true, approval_eligible: true, approval_blockers: []
};

test('a completed run is not presented as eligible unless the backend says so', () => {
    const trust = { ...trusted, approval_eligible: false,
        approval_blockers: ['a', 'b'] };
    const approval = row('Approval', {}, { trust });
    assert.equal(approval.description, 'blocked');
    assert.equal(approval.tooltip, 'a\nb');
    assert.equal(row('Verification', {}, { trust }).icon, 'warning');
});

test('untrusted evidence is never summarised as a result', () => {
    const trust = { server_generated: false, approval_eligible: false,
        approval_blockers: ['unsealed'] };
    for (const label of ['Verification', 'Mutation testing']) {
        assert.equal(row(label, {}, { trust }).description, 'not trusted');
    }
});

test('trusted, eligible evidence passes', () => {
    assert.equal(row('Verification', {}, { trust: trusted }).icon, 'pass');
    assert.match(row('Approval', {}, { trust: trusted }).description ?? '',
        /can be accepted/);
});
