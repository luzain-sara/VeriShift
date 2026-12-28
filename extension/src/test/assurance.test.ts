// All data here is MOCK DATA.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { assuranceHtml, logLines, programName } from '../views/assurancePage';

const run = {
    id: 5, name: '<img src=x>', status: 'completed',
    cobol_source: '       PROGRAM-ID. FEECALC.'
} as any;
const report = (mode: string) => ({
    schema_version: '1', execution_mode: mode, total: 5, killed: 4,
    survived: 1, timeout: 0, invalid: 0, suspected_equivalent: 0,
    mutants: ['killed', 'killed', 'killed', 'killed', 'survived'].map(
        (status, i) => ({ id: `M${i}`, line: 1, description: '<b>', status }))
});
const view = (extra: object) => ({
    evidence: null, mutation: report('mock'),
    verification: {
        schema_version: '1', execution_mode: 'mock', total: 2, matched: 2,
        mismatched: 0, errored: 0,
        cases: ['D0', 'D5'].map((test_case_id) => (
            { test_case_id, verdict: 'match' }))
    },
    stale: false, stale_reasons: [], ...extra
}) as any;

test('the panel shows the score, labels mock results and escapes names', () => {
    const page = assuranceHtml(run, view({}), 'n');
    assert.match(page, /MOCK: 4\/5 killed/);
    assert.match(page, /MOCK Assurance score 90%/);
    assert.match(page, /MOCK: 2 out of 2 passed/);
    assert.match(page, /class="verification" data-action="trace"/);
    assert.match(page, /1 surviving mutant/);
    assert.ok(!page.includes('<img') && !page.includes('<b>'));
    assert.equal(page.match(/<rect class="done"/g)?.length, 4);
    assert.ok(!page.includes('style='));
    assert.equal(programName(run), 'FEECALC');
});

test('results the backend does not vouch for show no score', () => {
    const stale = view({ stale: true, stale_reasons: ['MOCK'] });
    const page = assuranceHtml(run, stale, 'n');
    assert.ok(!page.includes('<svg') && !page.includes('Assurance score'));
    assert.match(logLines(run, stale).join('\n'), /out of date/);
});

test('a rejected run is shown as rejected', () => {
    const rejected = view({ acceptance: {
        verification_state: 'verified', human_decision: 'reject',
        verified_acceptance: false } });
    assert.match(assuranceHtml(run, rejected, 'n'), /badge bad">rejected</);
});
