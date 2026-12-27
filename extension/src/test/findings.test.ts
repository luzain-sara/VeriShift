// MOCK DATA in the shape of backend/app/reports.py. Nothing was executed.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CaseComparison, EvidenceView, ExecutionSide, VerificationRun } from '../models/run';
import { caseProblems } from '../services/findings';
import { evidenceMarkdown } from '../views/evidenceReport';
import { describeRun } from '../views/runDetails';

const ok: ExecutionSide = {
    status: 'ok', exit_code: 0, stderr: '', truncated: false, output_files: {}
};
const comparison = (
    changes: Partial<CaseComparison> = {}
): CaseComparison => ({
    test_case_id: 'T1', origin: 'initial', verdict: 'match', diffs: [],
    cobol: ok, python: ok, ...changes
});
const problems = (changes: Partial<CaseComparison>, outputs: string[] = []) =>
    caseProblems(comparison(changes), { id: 'T1', output_files: outputs })
        .join(' ');

test('each kind of failure is named', () => {
    assert.equal(problems({}), '');
    assert.match(problems({ verdict: 'python_error',
        python: { ...ok, status: 'timeout' } }), /Python timed out/);
    assert.match(problems({ verdict: 'infra_error',
        cobol: { ...ok, status: 'infra_error' } }), /Infrastructure error/);
    assert.match(problems({ verdict: 'python_error',
        python: { ...ok, status: 'runtime_error', exit_code: 2 } }), /exit code 2/);
    assert.match(problems({ verdict: 'mismatch', diffs: [
        { channel: 'stdout', expected: 'a', actual: 'b' }
    ] }), /Behaviour differs in: stdout/);
    assert.match(problems({ verdict: 'mismatch', python: {
        ...ok, undecoded_sha256: { stdout: 'ab' }
    } }), /not valid text in: stdout/);
});

test('a required file missing on both sides never shows as a pass', () => {
    assert.match(problems({}, ['out/R.DAT']),
        /COBOL did not write the required file R\.DAT.*Python did not write/);

    const run: VerificationRun = {
        id: 1, name: 'x', status: 'completed', created_at: '',
        cobol_source: 'x', python_source: 'y',
        test_cases: [{ id: 'T1', output_files: ['R.DAT'] }]
    };
    const view: EvidenceView = {
        evidence: null, mutation: null, stale: false, stale_reasons: [],
        verification: {
            schema_version: '1', execution_mode: 'docker', total: 1,
            matched: 1, mismatched: 0, errored: 0, cases: [comparison()]
        }
    };
    const row = describeRun(run, view)
        .find((item) => item.label === 'Verification');
    assert.equal(row?.icon, 'warning');
    assert.match(row?.description ?? '', /1 missing an output file/);

    const page = evidenceMarkdown(run, view, [], [{
        id: 'X-1', kind: 'decision', condition_text: 'A > 0',
        source_refs: [{ path: 'MAIN.cbl', start_line: 3, end_line: 5 }]
    }]);
    assert.match(page, /## Key findings/);
    assert.match(page, /MAIN\\\.cbl lines 3\\-5/);
});
