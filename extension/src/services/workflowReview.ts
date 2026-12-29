// Chooses which stored workflow runs to ask about and words the backend's answers.
// Nothing here compares, judges or approves: verdicts are the backend's. No 'vscode' import.
import { ApiError, errorMessage } from '../api/request';
import {
    StoredRun, WorkflowJudgement, WorkflowParity, WorkflowReviewState, WorkflowRunSummary
} from '../models/workflow';
import { quotaBlocked } from './provenance';
import { missingInputs } from './workflow';

export const short = (sha: string | null | undefined) => sha?.slice(0, 12) ?? 'unknown';

const finished = (run: WorkflowRunSummary) =>
    run.status === 'completed' || run.status === 'failed';

/** Python runs of this snapshot that can be compared, newest first as the backend lists them. */
export function pythonRuns(
    runs: WorkflowRunSummary[], snapshotId: number
): WorkflowRunSummary[] {
    return runs.filter((run) => run.side === 'python' && run.has_candidate &&
        run.snapshot_id === snapshotId);
}

/** The newest finished COBOL run of the same snapshot, plan and scenario. */
export function referenceRun(
    runs: WorkflowRunSummary[], python: WorkflowRunSummary
): WorkflowRunSummary | undefined {
    return runs.find((run) => run.side === 'cobol' && finished(run) &&
        run.snapshot_id === python.snapshot_id &&
        !!run.plan_sha256 && run.plan_sha256 === python.plan_sha256 &&
        !!run.scenario_sha256 && run.scenario_sha256 === python.scenario_sha256);
}

/** The nearest earlier Python run holding another candidate: what this one replaced. */
export function replacedRun(
    runs: WorkflowRunSummary[], run: WorkflowRunSummary
): WorkflowRunSummary | undefined {
    const seen = new Set<number>();
    let cursor = run;
    while (cursor.parent_run_id && !seen.has(cursor.parent_run_id)) {
        seen.add(cursor.parent_run_id);
        const parent = runs.find((item) => item.id === cursor.parent_run_id);
        if (!parent) {
            return undefined;
        }
        if (parent.side === 'python' && parent.candidate_sha256 !== run.candidate_sha256) {
            return parent;
        }
        cursor = parent;
    }
    return undefined;
}

/** A child that appeared for this run since "before": the sign that a repair was stored. */
export function newChild(
    runs: WorkflowRunSummary[], parent: WorkflowRunSummary, before: Set<number>
): WorkflowRunSummary | undefined {
    return runs.find((run) => !before.has(run.id) && run.side === 'python' &&
        run.parent_run_id === parent.id && run.origin === 'generated' &&
        run.candidate_sha256 !== parent.candidate_sha256);
}

export function parityReport(found: WorkflowParity): string {
    const lines = [
        `Comparison of Python run ${found.run_id} with COBOL run ${found.reference_run_id}, ` +
        `scenario "${found.scenario_id}"`,
        `Verdict: ${found.verdict.toUpperCase()}`,
        `First divergence: ${found.first_divergence ?? 'none reported'}`,
        `Step order preserved: ${found.order_preserved === null ? 'not known'
            : found.order_preserved ? 'yes' : 'NO'}`,
        `Candidate: ${found.candidate_sha256}`,
        found.execution_mode === 'docker' ? 'Ran in: Docker. This is not a z/OS result.'
            : 'MOCK: not executed in the sandbox.'
    ];
    for (const step of found.steps) {
        lines.push('', `${step.step_id}: ${step.verdict}` +
            (step.role ? ` [${step.role.replace(/_/g, ' ')}]` : ''));
        if (step.differing.length) {
            lines.push(`  differs in: ${step.differing.join(', ')}`);
        }
        lines.push(`  COBOL ${step.reference.status} rc=${step.reference.return_code ?? 'none'}, ` +
            `Python ${step.candidate.status} rc=${step.candidate.return_code ?? 'none'}`);
    }
    const datasets = Object.entries(found.final_datasets);
    if (datasets.length) {
        lines.push('', 'Final datasets: ' +
            datasets.map(([name, verdict]) => `${name} ${verdict}`).join(', '));
    }
    return lines.join('\n') + '\n';
}

export interface Difference {
    label: string;
    cobol: string;
    python: string;
}

/** The two contents behind every "differing" entry, taken from the two stored runs. */
export function differences(
    found: WorkflowParity, cobol: StoredRun, python: StoredRun
): Difference[] {
    const content = (run: StoredRun, stepId: string, what: string): string | undefined => {
        const step = run.execution?.steps.find((item) => item.step_id === stepId);
        if (what === 'stdout') {
            return step?.stdout;
        }
        const dataset = what.slice('dataset:'.length);
        const dd = run.candidate?.plan?.steps.find((item) => item.step_id === stepId)
            ?.bindings.filter((binding) => binding.dataset === dataset)
            .map((binding) => binding.dd)
            .find((name) => step?.outputs[name] !== undefined);
        return dd ? step?.outputs[dd] : run.execution?.final_datasets[dataset];
    };
    return found.steps.flatMap((step) => step.differing.map((what) => {
        const side = (run: StoredRun, outcome: typeof step.reference) =>
            what === 'status' ? outcome.status
                : what === 'return_code' ? String(outcome.return_code ?? 'none')
                    : content(run, step.step_id, what) ?? '(not recorded)';
        return {
            label: `${step.step_id} ${what}`,
            cobol: side(cobol, step.reference),
            python: side(python, step.candidate)
        };
    }));
}

/** One line that never calls "awaiting review" a success. */
export function judgementHeadline(found: WorkflowJudgement): string {
    if (found.decision === 'incomplete') {
        return `Judgement INCOMPLETE: ${found.missing.length} run(s) are missing.`;
    }
    if (found.decision === 'rejected') {
        return 'Judgement: REJECTED by the backend.';
    }
    return found.all_scenarios_match
        ? 'Awaiting human review. All retained scenarios match. This is not an approval.'
        : 'Awaiting human review, but NOT all scenarios match. This is not a success.';
}

export function judgementReport(found: WorkflowJudgement): string {
    const lines = [
        `Judgement of run ${found.run_id} (candidate ${short(found.candidate_sha256)}) ` +
        `against run ${found.parent_run_id} (candidate ${short(found.parent_candidate_sha256)})`,
        judgementHeadline(found),
        `Decision: ${found.decision}`,
        `All scenarios match: ${found.all_scenarios_match ? 'yes' : 'no'}`,
        `Eligible for review: ${found.review_eligible ? 'yes' : 'no'}`,
        found.execution_mode === 'docker' ? 'Ran in: Docker. This is not a z/OS result.'
            : found.execution_mode === 'mock' ? 'MOCK: not executed in the sandbox.'
                : 'Ran in: not reported.'
    ];
    for (const item of found.unresolved) {
        lines.push(`Unresolved: ${item.scenario_id}, ` + (item.step_id ?? item.dataset ??
            'step order') + `: ${item.verdict}`);
    }
    lines.push(...found.regressions.map((item) => `Regression: ${item}`));
    lines.push(...found.target_still_differs.map((item) => `Target still differs: ${item}`));
    lines.push(...found.missing.map((item) => `Missing: scenario ${item.scenario_id}, ` +
        `${item.side} run, ${item.candidate} the repair`));
    lines.push('A judgement is not acceptance: use Review to see whether it can be accepted.');
    return lines.join('\n') + '\n';
}

const REFUSALS: { [code: string]: string } = {
    workflow_run_not_found: 'The backend does not have that workflow run.',
    run_not_ready: 'A run has not finished yet.',
    candidate_not_ready: 'That run has no Python candidate yet.',
    incompatible_runs: 'The two runs did not execute the same thing.',
    invalid_reference: 'The backend needs a Python run compared with a COBOL run.',
    stale_candidate: 'The run now holds another candidate. Compare again.',
    not_repairable: 'The backend cannot repair this: there is no clear first divergence.',
    repair_in_progress: 'A repair of this run is already being generated.',
    attempts_exhausted: 'All repair attempts for this candidate are used.',
    budget_exceeded: 'The repair is over the backend\'s budget.',
    workflow_queue_full: 'The backend\'s run queue is full. Try again later.',
    gemini_failed: 'The model produced no repair.',
    invalid_proposal: 'The model\'s proposal was not usable.',
    repair_failed: 'The repair failed in the backend.',
    gemini_unavailable: 'Gemini is not configured on this backend.',
    no_parent_candidate: 'This candidate did not replace another, so there is nothing to judge.',
    no_repair_target: 'The change does not touch the program that first differed.',
    stale_evidence: 'The verification evidence changed since it was shown.',
    not_eligible: 'The backend says this candidate cannot be accepted.',
    evidence_revision_required: 'The backend needs the evidence that was reviewed.',
    no_change: 'The edit does not change the Python.',
    candidate_too_large: 'The edited Python is too large for the backend.',
    invalid_candidate: 'The backend did not take that Python as a candidate.'
};

/** A refusal in plain words; anything else keeps its own message. */
export function refusal(error: unknown): string {
    if (!(error instanceof ApiError)) {
        return errorMessage(error);
    }
    if (error.status === 404 && !error.code) {
        return 'This backend does not support this. Nothing was changed.';
    }
    const known = error.code ? REFUSALS[error.code] : undefined;
    if (!known) {
        return error.message;
    }
    const cause = error.detail?.error;
    const differing = error.detail?.differing;
    return (typeof cause === 'string' && quotaBlocked(cause) ? 'Quota blocked. ' : '') + known +
        (Array.isArray(differing) && differing.length ? ` Differs: ${differing.join(', ')}.` : '') +
        ` (${error.code})`;
}

const BLOCKERS: { [code: string]: string } = {
    not_verified: 'the Python has not run on this input',
    no_original_run: 'the original COBOL has not run on this input',
    missing_input_discrepancy:
        'with the input withheld, the Python does not behave like the original',
    missing_input_unproven: 'with the input withheld, equal behaviour could not be shown ' +
        '(timeout, compile error, truncated output or a step not executed)',
    execution_not_completed: 'a run is unfinished or hit an infrastructure error',
    mismatch: 'the Python differs from the original',
    inconclusive: 'the comparison could not decide',
    scenarios_unreadable: 'scenarios.json or a required input cannot be used'
};

/** The recorded decision, as the backend reports it now. Connect stores none. */
export function approvalStatus(state: WorkflowReviewState): string {
    const last = [...state.reviews].reverse().find((item) => item.decision !== 'edit');
    if (state.human_decision) {
        return (state.human_decision === 'approve' ? 'ACCEPTED' : 'REJECTED') +
            (last ? ` by ${last.reviewer}` : '');
    }
    return last?.decision === 'approve'
        ? 'not accepted (an earlier acceptance no longer applies: the evidence changed)'
        : 'not accepted (no decision)';
}

export function reviewReport(state: WorkflowReviewState): string {
    const lines = [
        `Review of candidate ${state.candidate_sha256} (run ${state.run_id})`,
        `Approval: ${approvalStatus(state)}`,
        `Can be accepted: ${state.eligible ? 'yes' : 'no'}`,
        '', `Required scenarios (${state.required_scenarios.length}):`
    ];
    for (const item of state.required_scenarios) {
        lines.push(`  ${item.scenario_id} [${item.input_sha256.slice(0, 8)}, ` +
            `${item.sources.join(' and ')}]: ${item.verdict ?? 'no verdict'}, ` +
            `Python run ${item.python_run_id ?? 'none'}, COBOL run ${item.cobol_run_id ?? 'none'}`);
        const missing = missingInputs(item);
        if (missing) {
            lines.push(`    ${missing}`);
        }
    }
    if (state.blockers.length) {
        lines.push('', 'Blockers:', ...state.blockers.map((item) => `  ${item.code}` +
            (item.scenario_id ? `: scenario ${item.scenario_id}` : '') +
            (item.run_id ? `, run ${item.run_id}` : '') +
            (BLOCKERS[item.code] ? ` - ${BLOCKERS[item.code]}` : '')));
    }
    if (state.reviews.length) {
        lines.push('', 'History:', ...state.reviews.map((item) =>
            `  ${item.created_at} ${item.decision} by ${item.reviewer}` +
            (item.comment ? `: ${item.comment}` : '')));
    }
    lines.push('', 'Only inputs that were declared or run are covered. ' +
        'Acceptance is a local record; nothing is deployed.');
    return lines.join('\n') + '\n';
}
