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
    survived: 1, timeout: 0, invalid: 0, suspected_equivalent: 0, mutants: []
});
const view = (extra: object) => ({
    evidence: null, verification: null, mutation: report('mock'),
    stale: false, stale_reasons: [], ...extra
}) as any;

test('the panel shows the score, labels mock results and escapes names', () => {
    const page = assuranceHtml(run, view({}), 'n');
    assert.match(page, /MOCK: 4\/5 killed/);
    assert.match(page, /80% &middot; 1 surviving/);
    assert.ok(!page.includes('<img'));
    assert.match(page, /class="done" width="80%"/);
    assert.ok(!page.includes('style='));
    assert.equal(programName(run), 'FEECALC');
});

test('results the backend does not vouch for show no score', () => {
    const stale = view({ stale: true, stale_reasons: ['MOCK'] });
    assert.ok(!assuranceHtml(run, stale, 'n').includes('<svg'));
    assert.match(logLines(run, stale).join('\n'), /out of date/);
});
