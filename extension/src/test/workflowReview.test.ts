// All backend answers here are MOCK DATA in the shapes of docs/v2/WORKFLOW_LIFECYCLE_API.md
// (backend 1a2a192). Nothing here shows that a real backend behaves this way.
import { commandFor, dialog, diffs, offered, panel, script } from './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import * as path from 'node:path';
import { test } from 'node:test';
import { ProjectsApi, REPAIR_TIMEOUT_MS } from '../api/projects';
import { ApiError, requestJson } from '../api/request';
import { CommandContext } from '../commands/context';
import { registerJobs } from '../commands/jobs';
import {
    allowPreview, candidates, compare, decide, reverify
} from '../commands/workflowReview';
import { buildGraph } from '../services/jobGraph';
import {
    missingInputs, runFailure, scenarioFields, storedCandidate, uploadFiles
} from '../services/workflow';
import {
    approvalStatus, differences, judgementHeadline, judgementReport, newChild, parityReport,
    referenceRun, refusal, replacedRun, reviewReport
} from '../services/workflowReview';
import { fixtures } from './workflowReviewFixtures';
import { jobGraphHtml } from '../views/jobGraphPage';

const {
    run, cobol, python, child, parity, judgement, reviewState, backend, review
} = fixtures;
const pickFirst = (items: any[]) => items[0];

test('the reference is the newest finished COBOL run of the same snapshot, plan and scenario', () => {
    const runs = [
        run(9, 'cobol', { status: 'running' }),
        run(8, 'cobol', { scenario_sha256: 'other' }),
        run(7, 'cobol', { plan_sha256: 'other' }),
        run(6, 'cobol', { snapshot_id: 2 }),
        run(5, 'python'),
        run(4, 'cobol', { status: 'failed' }),
        run(3, 'cobol')
    ];
    assert.equal(referenceRun(runs, python)?.id, 4);
    assert.equal(referenceRun(runs.slice(0, 5), python), undefined);
});

test('a COBOL run that carries a candidate is not taken for a Python run', () => {
    const runs = [run(2, 'cobol', { has_candidate: true }), run(1, 'python')];
    assert.equal(storedCandidate(runs, 1)?.id, 1);
});

test('lineage follows parents to the candidate that was replaced', () => {
    const preview = run(4, 'python', { candidate_sha256: 'b', parent_run_id: 3 });
    const runs = [preview, child, cobol, python];
    assert.equal(replacedRun(runs, preview)?.id, 1);
    assert.equal(replacedRun(runs, python), undefined);
    assert.equal(newChild(runs, python, new Set([1, 2]))?.id, 3);
    // Seen before the request, so it is an earlier attempt.
    assert.equal(newChild(runs, python, new Set([1, 2, 3])), undefined);
});

test('parity is reported with the backend verdict, divergence, roles and differences', () => {
    const text = parityReport(parity('mismatch'));
    assert.match(text, /Verdict: MISMATCH/);
    assert.match(text, /First divergence: TOTAL\.RUN/);
    assert.match(text, /TOTAL\.RUN: mismatch \[first divergence\]/);
    assert.match(text, /differs in: stdout, dataset:DEMO\.OUT/);
    assert.match(text, /DEMO\.OUT mismatch/);
    assert.match(parityReport(parity('match')), /Verdict: MATCH\nFirst divergence: none/);
    assert.match(parityReport({ ...parity('match'), execution_mode: 'mock' }), /MOCK/);
});

test('differing contents come from the two stored runs, a dataset by its DD', () => {
    const found = differences(parity('mismatch'), cobol, python);
    assert.deepEqual(found, [
        { label: 'TOTAL.RUN stdout', cobol: 'TOTAL 90\n', python: 'TOTAL 50\n' },
        { label: 'TOTAL.RUN dataset:DEMO.OUT', cobol: '00090\n', python: '00050\n' }
    ]);
});

test('awaiting review is never worded as success', () => {
    const clean = judgementHeadline(judgement('awaiting_review', { all_scenarios_match: true }));
    assert.match(clean, /Awaiting human review.*not an approval/);
    const partial = judgementHeadline(judgement('awaiting_review'));
    assert.match(partial, /NOT all scenarios match.*not a success/);
    assert.match(judgementHeadline(judgement('rejected')), /REJECTED/);
    const incomplete = judgement('incomplete', { missing: [{
        scenario_id: 'large', scenario_sha256: 's1', candidate: 'after', side: 'python'
    }] });
    assert.match(judgementHeadline(incomplete), /INCOMPLETE: 1 run/);
    assert.match(judgementReport(incomplete), /Missing: scenario large, python run, after/);
    for (const found of [clean, partial]) {
        assert.doesNotMatch(found, /passed|successful|\baccepted\b/i);
    }
});

test('every documented refusal has its own words, and a quota says so', () => {
    const codes = ['workflow_run_not_found', 'run_not_ready', 'candidate_not_ready',
        'incompatible_runs', 'invalid_reference', 'stale_candidate', 'not_repairable',
        'repair_in_progress', 'attempts_exhausted', 'budget_exceeded', 'workflow_queue_full',
        'gemini_failed', 'invalid_proposal', 'repair_failed', 'gemini_unavailable',
        'no_parent_candidate', 'no_repair_target'];
    const said = codes.map((code) => refusal(new ApiError('http', 'raw', 409, code)));
    said.forEach((text, i) => assert.match(text, new RegExp(`\\(${codes[i]}\\)$`)));
    assert.equal(new Set(said.map((text) => text.replace(/ \(.*/, ''))).size, codes.length);
    assert.match(refusal(new ApiError('http', 'raw', 502, 'gemini_failed', { error: 'quota' })),
        /^Quota blocked\./);
    assert.match(refusal(new ApiError('http', 'raw', 409, 'incompatible_runs',
        { differing: ['plan_sha256'] })), /Differs: plan_sha256/);
    assert.match(refusal(new ApiError('http', 'Not Found', 404)), /does not support/);
    assert.equal(refusal(new ApiError('http', 'as sent', 500, 'new_code')), 'as sent');
});

test('the error detail of the backend is kept', async () => {
    const real = global.fetch;
    global.fetch = async () => new Response(JSON.stringify(
        { detail: { code: 'gemini_failed', message: 'no repair', error: 'quota' } }),
    { status: 502 });
    try {
        await assert.rejects(requestJson('http://mock.invalid', '/x', 1000),
            (error: ApiError) => error.detail?.error === 'quota');
    } finally {
        global.fetch = real;
    }
});

test('the three routes are called as documented, repair with a long timeout', async () => {
    const calls: unknown[][] = [];
    const api = new ProjectsApi(async (...args) => { calls.push(args); return {}; });
    await api.workflowParity(3, 2);
    await api.repairWorkflow(3, { reference_run_id: 2, expected_candidate_sha256: 'a' });
    await api.workflowJudgement(4);
    assert.deepEqual(calls, [
        ['/api/workflow-runs/3/parity?reference_run_id=2'],
        ['/api/workflow-runs/3/repair',
            { reference_run_id: 2, expected_candidate_sha256: 'a' }, REPAIR_TIMEOUT_MS],
        ['/api/workflow-runs/4/judgement']
    ]);
    assert.ok(REPAIR_TIMEOUT_MS >= 5 * 60_000);
});

test('with no COBOL run, Connect explains and offers to run it', async () => {
    const api = backend([python]);
    let shown = script([undefined]);
    await compare(review(api), python);
    assert.match(shown[0], /no finished COBOL run/);
    assert.deepEqual(api.calls, []);

    shown = script(['Run COBOL', undefined]);
    await compare(review(api), python);
    assert.deepEqual(api.calls[0], ['create', {
        project_id: 1, snapshot_id: 1, side: 'cobol', scenario_id: 'large',
        datasets: { 'DEMO.IN': '1\n' }, candidate_run_id: 1
    }]);
    assert.equal(api.calls[1][0], 'parity');
});

test('a match offers no repair; a mismatch shows diffs', async () => {
    let api = backend([cobol, python], { verdict: 'match' });
    script(['Repair...', 'Ask for a repair']);
    await compare(review(api), python);
    assert.deepEqual(api.calls, [['parity', 1, 2]]);

    api = backend([cobol, python]);
    diffs.length = 0;
    script(['Show differences', undefined], [(items: any[]) => items[1], undefined]);
    await compare(review(api), python);
    assert.deepEqual(diffs, [{
        title: 'TOTAL.RUN dataset:DEMO.OUT: COBOL and Python', left: '00090\n', right: '00050\n'
    }]);
});

test('repair is confirmed first, then sent once with the hash and reference', async () => {
    let api = backend([cobol, python]);
    script(['Repair...', undefined]);
    await compare(review(api), python);
    assert.deepEqual(api.calls, [['parity', 1, 2]]);

    api = backend([cobol, python]);
    const shown = script(['Repair...', 'Ask for a repair', undefined]);
    await compare(review(api), python);
    assert.deepEqual(api.calls.filter((call) => call[0] === 'repair'),
        [['repair', 1, { reference_run_id: 2, expected_candidate_sha256: 'a' }]]);
    assert.match(shown.at(-1)!, /not verified on all scenarios/);
});

test('a lost repair answer finds the child and never asks again', async () => {
    for (const stored of [true, false]) {
        const api = backend([cobol, python], { repairLost: stored ? 'stored' : 'nothing' });
        script(['Repair...', 'Ask for a repair', undefined]);
        const task = compare(review(api), python);
        if (stored) {
            await task;
        } else {
            await assert.rejects(task, /no repaired run yet.*Nothing was sent twice/s);
        }
        assert.equal(api.calls.filter((call) => call[0] === 'repair').length, 1);
    }
});

test('a refused repair is passed on, not retried', async () => {
    const api = backend([cobol, python], {
        repairError: new ApiError('http', 'x', 409, 'attempts_exhausted')
    });
    script(['Repair...', 'Ask for a repair']);
    await assert.rejects(compare(review(api), python), { code: 'attempts_exhausted' });
    assert.equal(api.calls.filter((call) => call[0] === 'repair').length, 1);
});

test('missing scenarios are run again with their stored inputs, one COBOL run each', async () => {
    const earlier = run(5, 'python', {
        scenario_sha256: 's2', scenario: { id: 'small', datasets: { 'DEMO.IN': '2\n' } }
    });
    const missing = ([['cobol', 'before'], ['cobol', 'after'], ['python', 'after']] as const)
        .map(([side, candidate]) =>
            ({ scenario_id: 'small', scenario_sha256: 's2', side, candidate }));
    const api = backend([earlier, child, cobol, python], {
        judgements: [judgement('incomplete', { missing }), judgement('awaiting_review')]
    });
    const shown = script([]);
    await reverify(review(api), child);
    const common = {
        project_id: 1, snapshot_id: 1, scenario_id: 'small', datasets: { 'DEMO.IN': '2\n' }
    };
    assert.deepEqual(api.calls.filter((call) => call[0] === 'create').map((call) => call[1]), [
        { ...common, side: 'cobol', candidate_run_id: 1 },
        { ...common, side: 'python', candidate_run_id: 3 }
    ]);
    assert.match(shown.at(-1)!, /not a success/);
});

test('candidates come from the runs, and preview shows the judgement first', async () => {
    const api = backend([child, cobol, python],
        { judgements: [judgement('rejected'), judgement('rejected')] });
    let shown = script([undefined], [pickFirst, 'Preview this candidate']);
    await candidates(review(api), []);
    assert.deepEqual(offered[0].map((item) => item.run.id), [3, 1]);
    assert.match(offered[0][0].detail, /replaced candidate a of run 1/);
    assert.deepEqual(offered[1],
        ['Review: accept or reject', 'Show judgement', 'Re-verify all scenarios',
            'Compare with COBOL', 'Preview this candidate', 'Edit Python']);
    assert.match(shown[0], /Preview candidate b\?[\s\S]*REJECTED[\s\S]*not approval/);
    assert.deepEqual(api.calls, [['judgement', 3]]);

    shown = script(['Preview'], [pickFirst, 'Preview this candidate']);
    await candidates(review(api), []);
    assert.deepEqual(api.calls.at(-1),
        ['create', { project_id: 1, side: 'python', candidate_run_id: 3 }]);
});

test('the job graph buttons reach the backend, and Preview asks about a repair', async () => {
    const api = backend([child, cobol, python], {
        judgements: []   // cannot be read
    });
    let opened = 0;
    dialog.folder = path.join(__dirname, '..', '..', 'samples', 'bank-batch');
    registerJobs(new CommandContext(
        { baseUrl: 'http://mock.invalid', projects: api } as any, {} as any,
        { openWorkflowPython: async () => { opened += 1; } } as any, {} as any), 1);
    script([], [pickFirst]);
    await commandFor('verishift.discoverJobs')();

    let shown = script(['Run', undefined], [pickFirst]);
    await panel.send!({ action: 'preview' });
    assert.match(shown.at(-1)!, /No judgement could be read.*unverified/s);
    assert.equal(api.calls.filter((call) => call[0] === 'create').length, 0);

    shown = script(['Upload', undefined], [pickFirst]);
    await panel.send!({ action: 'compare' });
    assert.match(shown[0], /to find their workflow runs\?/);
    assert.ok(api.calls.some((call) => call[0] === 'parity'));
    assert.equal(opened, 0);
});

test('the job graph page itself has no Accept or Reject button', () => {
    const html = jobGraphHtml(buildGraph([]), 'x', 'n');
    assert.match(html, /data-action="compare"/);
    assert.match(html, /data-action="candidates"/);
    assert.doesNotMatch(html, /Accept|Reject|Approve/i);
});

const record = (decision: 'approve' | 'reject' | 'edit', reviewer = 'Ann') =>
    ({ decision, reviewer, comment: '', created_at: '2026-12-29' });
const reviewsSent = (api: ReturnType<typeof backend>) =>
    api.calls.filter((call) => call[0] === 'review');

test('Accept is offered only when the backend says eligible', async () => {
    let api = backend([python], { reviews: [reviewState()] });
    script(['Accept']);
    await decide(review(api), 1);
    // The fake answers "Accept" although only Reject was offered; a real window cannot.
    let shown = script([undefined]);
    await decide(review(api), 1);
    assert.match(shown[0], /cannot be accepted/);

    const offered: string[][] = [];
    const vscode = require('vscode');
    const real = vscode.window.showInformationMessage;
    vscode.window.showInformationMessage = async (_: string, ...buttons: string[]) => {
        offered.push(buttons);
        return undefined;
    };
    for (const eligible of [false, true]) {
        api = backend([python], { reviews: [reviewState({ eligible })] });
        await decide(review(api), 1);
    }
    vscode.window.showInformationMessage = real;
    assert.deepEqual(offered, [['Reject'], ['Accept', 'Reject']]);
});

test('a decision sends back exactly the two hashes that were shown', async () => {
    for (const [button, decision] of [['Accept', 'approve'], ['Reject', 'reject']]) {
        const api = backend([python], { reviews: [reviewState({ eligible: true })] });
        script([button]);
        require('vscode').window.showInputBox = async () => 'ok';
        await decide(review(api), 1);
        assert.deepEqual(reviewsSent(api), [['review', 1, {
            reviewer: 'Tester', decision, comment: 'ok',
            expected_candidate_sha256: 'a', expected_evidence_revision: 'e1'
        }]]);
    }
});

test('on a 409 the state is read again and nothing is sent again by itself', async () => {
    const api = backend([python], {
        reviews: [reviewState({ eligible: true }),
            reviewState({ eligible: true, evidence_revision: 'e2' })],
        reviewError: new ApiError('http', 'x', 409, 'stale_evidence')
    });
    require('vscode').window.showInputBox = async () => '';
    const shown = script(['Accept', undefined]);
    await decide(review(api), 1);
    assert.equal(reviewsSent(api).length, 1);
    assert.match(shown.join('\n'), /evidence changed.*Nothing was recorded/s);
});

test('missing required scenarios are run with their own inputs', async () => {
    const wanted = {
        scenario_id: 'large', input_sha256: 'i', sources: ['declared'],
        datasets: { 'DEMO.IN': '9\n' }, python_run_id: null, cobol_run_id: null, verdict: null
    };
    const api = backend([python], { reviews: [
        reviewState({ blockers: [{ code: 'not_verified', scenario_id: 'large', input_sha256: 'i' }],
            required_scenarios: [wanted] }),
        reviewState()
    ] });
    script(['Run missing scenarios', undefined]);
    await decide(review(api), 1);
    const common = { project_id: 1, snapshot_id: 1, scenario_id: 'large',
        datasets: { 'DEMO.IN': '9\n' }, candidate_run_id: 1 };
    assert.deepEqual(api.calls.map((call) => call[1]),
        [{ ...common, side: 'python' }, { ...common, side: 'cobol' }]);
});

test('the decision shown is the backend\'s, and a lapsed acceptance is not one', () => {
    assert.equal(approvalStatus(reviewState(
        { human_decision: 'approve', reviews: [record('approve'), record('edit', 'Bo')] })),
    'ACCEPTED by Ann');
    assert.equal(approvalStatus(reviewState(
        { human_decision: 'reject', reviews: [record('reject')] })), 'REJECTED by Ann');
    assert.match(approvalStatus(reviewState({ reviews: [record('approve')] })),
        /not accepted.*no longer applies/);
    const text = reviewReport(reviewState({
        blockers: [{ code: 'mismatch', scenario_id: 'large' }], reviews: [record('reject')]
    }));
    assert.match(text, /mismatch: scenario large/);
    assert.match(text, /reject by Ann/);
});

test('previewing an accepted candidate warns that the acceptance will lapse', async () => {
    const output = { appendLine() {} } as any;
    const api = backend([python], { reviews: [reviewState(
        { human_decision: 'approve', reviews: [record('approve')] })] });
    let shown = script([undefined]);
    assert.equal(await allowPreview(api as any, output, [python], python), false);
    assert.match(shown[0], /ACCEPTED by Ann[\s\S]*cancels the acceptance/);

    // Nothing decided and nothing replaced: the status is shown without a question.
    shown = script([]);
    const fresh = backend([python], { reviews: [reviewState()] });
    assert.equal(await allowPreview(fresh as any, output, [python], python), true);
    assert.match(shown[0], /not accepted \(no decision\)/);
});

test('an edit is sent from the changed copy with the hash it was opened from', async () => {
    const api = backend([python], { reviews: [reviewState()] });
    const session = review(api);
    let text = '';
    const vscode = require('vscode');
    const open = vscode.workspace.openTextDocument;
    vscode.workspace.openTextDocument = async (options: { content: string }) => {
        text = options.content;
        return { isClosed: false, getText: () => text };
    };
    script([undefined], [pickFirst, 'Edit Python']);
    await candidates(session, []);
    assert.deepEqual(api.calls, []);
    text = 'print(91)\r\n';
    script([undefined], [pickFirst, 'Submit the edit']);
    await candidates(session, []);
    vscode.workspace.openTextDocument = open;
    assert.deepEqual(api.calls, [['edit', 1, {
        editor: 'Tester', comment: 'Edited in VS Code', expected_candidate_sha256: 'a',
        modules: { TOTAL: 'print(91)\n' }
    }]]);
    assert.equal(session.drafts.size, 0);
});

test('scenarios.json is uploaded as the folder has it', () => {
    const files = uploadFiles(buildGraph([]), [], 'x', '\uFEFF[{"id":"a","datasets":{}}]\r\n');
    assert.deepEqual(files.find((file) => file.path === 'scenarios.json')?.content,
        '[{"id":"a","datasets":{}}]\n');
    assert.ok(!uploadFiles(buildGraph([]), [], 'x').some((f) => f.path === 'scenarios.json'));
});

const absent = { id: 'no-input', datasets: {}, absent: ['DEMO.IN'] };

test('a missing input and an empty one are sent and worded differently', () => {
    const empty = { id: 'empty', datasets: { 'DEMO.IN': '' } };
    assert.deepEqual(scenarioFields(absent),
        { scenario_id: 'no-input', datasets: {}, absent_datasets: ['DEMO.IN'] });
    assert.deepEqual(scenarioFields(empty),
        { scenario_id: 'empty', datasets: { 'DEMO.IN': '' } });
    assert.equal(missingInputs(absent), 'no file at all: DEMO.IN');
    assert.equal(missingInputs(empty), 'empty file: DEMO.IN');
});

test('the COBOL run for a missing-input Python run withholds the same input', async () => {
    const withheld = run(1, 'python', { scenario: absent, scenario_sha256: 's2' });
    const api = backend([withheld]);
    script(['Run COBOL', undefined]);
    await compare(review(api), withheld);
    assert.deepEqual(api.calls[0], ['create', {
        project_id: 1, snapshot_id: 1, side: 'cobol', scenario_id: 'no-input',
        datasets: {}, absent_datasets: ['DEMO.IN'], candidate_run_id: 1
    }]);
});

test('a required missing input is run on both sides under one scenario', async () => {
    const wanted = {
        scenario_id: 'absent-DEMO.IN', input_sha256: 'h', sources: ['known_requirement'],
        datasets: {}, absent: ['DEMO.IN'], python_run_id: null, cobol_run_id: null,
        verdict: null
    };
    const api = backend([python], { reviews: [
        reviewState({
            blockers: [{ code: 'not_verified', input_sha256: 'h' }],
            required_scenarios: [wanted]
        }),
        reviewState()
    ] });
    script(['Run missing scenarios', undefined]);
    await decide(review(api), 1);
    const made = api.calls.filter((call) => call[0] === 'create').map((call) => call[1]);
    assert.deepEqual(made.map((body) => body.side), ['python', 'cobol']);
    for (const body of made) {
        assert.equal(body.scenario_id, 'absent-DEMO.IN');
        assert.deepEqual(body.absent_datasets, ['DEMO.IN']);
        assert.deepEqual(body.datasets, {});
    }
});

test('the missing-input blockers are explained, not only named', () => {
    const text = reviewReport(reviewState({ blockers: [
        { code: 'missing_input_discrepancy' }, { code: 'missing_input_unproven' }
    ] }));
    assert.match(text, /missing_input_discrepancy - with the input withheld.*not behave like/);
    assert.match(text, /missing_input_unproven - .*could not be shown/);
    assert.match(text, /Can be accepted: no/);
});

test('a failure with an input withheld is not worded as a plain fault', () => {
    const failed = { id: 9, side: 'cobol', status: 'failed', error_code: null } as any;
    assert.match(runFailure(failed, true)!, /input was withheld.*Compare with COBOL/);
    assert.doesNotMatch(runFailure(failed)!, /withheld/);
});
