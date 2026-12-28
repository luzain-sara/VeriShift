// Decides what the rows under a run say. No 'vscode' import: only plain data.
// The wording rules follow Studio (frontend/src/lib/runState.ts), so both
// clients describe the same run in the same way.
import {
    CaseComparison,
    EvidenceView,
    MutationReport,
    Trust,
    VerificationReport,
    VerificationRun
} from '../models/run';
import { missingOutputs } from '../services/findings';

/** What clicking a row opens. */
export type RunPage = 'cobol' | 'python' | 'compare' | 'evidence';

export interface DetailRow {
    label: string;
    description?: string;
    tooltip?: string;
    icon: string;
    shows?: RunPage;
}

export function describeRun(
    run: VerificationRun,
    view: EvidenceView
): DetailRow[] {
    return [
        progressRow(run),
        {
            label: 'COBOL source',
            tooltip: 'Open the original COBOL (read-only)',
            icon: 'file-code',
            shows: 'cobol'
        },
        run.python_source
            ? {
                label: 'Generated Python',
                tooltip: 'Open the current Python candidate (read-only)',
                icon: 'file-code',
                shows: 'python'
            }
            : {
                label: 'Generated Python',
                description: 'not available yet',
                icon: 'circle-slash'
            },
        ...(run.python_source
            ? [{
                label: 'Compare COBOL and Python',
                tooltip: 'Open both side by side',
                icon: 'diff',
                shows: 'compare' as const
            }]
            : []),
        { ...verificationRow(run, view), shows: 'evidence' },
        { ...mutationRow(run, view), shows: 'evidence' },
        ...(view.trust
            ? [{ ...approvalRow(view.trust), shows: 'evidence' as const }]
            : []),
        ...acceptanceRows(view)
    ];
}

/** "Verified acceptance" is said only when the backend says so. */
function acceptanceRows(view: EvidenceView): DetailRow[] {
    const { acceptance } = view;
    if (acceptance?.verified_acceptance) {
        return [{
            label: 'Acceptance',
            description: 'verified acceptance',
            icon: 'verified',
            shows: 'evidence'
        }];
    }
    if (acceptance?.human_decision === 'approve') {
        return [{
            label: 'Acceptance',
            description: 'approved, NOT a verified acceptance',
            tooltip: `Verification: ${acceptance.verification_state}`,
            icon: 'warning',
            shows: 'evidence'
        }];
    }
    return [];
}

/** Eligibility comes from the backend, never from the run's status. */
function approvalRow(trust: Trust): DetailRow {
    return trust.approval_eligible
        ? {
            label: 'Approval',
            description: 'can be accepted after review',
            icon: 'unlock'
        }
        : {
            label: 'Approval',
            description: 'blocked',
            tooltip: trust.approval_blockers.join('\n'),
            icon: 'lock'
        };
}

function progressRow(run: VerificationRun): DetailRow {
    const progress = run.progress;
    if (!progress) {
        return { label: 'Progress', description: run.status, icon: 'pulse' };
    }

    const words = progress.stage.replace(/_/g, ' ');
    const counts = progress.total
        ? ` (${progress.completed ?? 0}/${progress.total})`
        : '';

    return {
        label: 'Progress',
        description: words + counts,
        tooltip: progress.message || undefined,
        icon: 'pulse'
    };
}

function verificationRow(run: VerificationRun, view: EvidenceView): DetailRow {
    const label = 'Verification';
    const report = currentReport<VerificationReport>(view, 'verification');

    const unavailable = noResult(label, run, view, report);
    if (unavailable) {
        return unavailable;
    }

    const { total, matched, mismatched, errored, cases, execution_mode } =
        report as VerificationReport;
    if (total === 0) {
        return { label, description: 'nothing compared', icon: 'warning' };
    }

    const verified = new Set(cases.map((item) => item.test_case_id));
    const missing = (run.test_cases ?? [])
        .map((item) => item.id)
        .filter((id) => !verified.has(id));

    const parts = [`${matched}/${total} matched`];
    if (mismatched) { parts.push(`${mismatched} differ`); }
    if (errored) { parts.push(`${errored} not compared`); }
    if (missing.length) { parts.push(`${missing.length} not verified yet`); }

    const executed = view.execution;
    const partial = executed !== undefined && executed.coverage !== 'complete';
    if (partial) {
        parts.push(
            `only ${executed.cases_executed}/${executed.cases_total} executed`);
    }

    const byId = new Map((run.test_cases ?? []).map((t) => [t.id, t]));
    const count = (test: (item: CaseComparison) => boolean) =>
        cases.filter(test).length;
    const timedOut = count((item) =>
        [item.cobol, item.python].some((side) => side?.status === 'timeout'));
    const infrastructure = count((item) => item.verdict === 'infra_error');
    const noOutput = count((item) =>
        missingOutputs(item, byId.get(item.test_case_id)).length > 0);
    if (timedOut) { parts.push(`${timedOut} timed out`); }
    if (infrastructure) {
        parts.push(`${infrastructure} infrastructure errors`);
    }
    if (noOutput) { parts.push(`${noOutput} missing an output file`); }

    const failed = matched !== total;
    const incomplete =
        view.trust?.approval_eligible === false ||
        noOutput > 0 ||
        partial ||
        missing.length > 0 ||
        run.status !== 'completed' ||
        execution_mode === 'mock';

    return withMockLabel(execution_mode, {
        label,
        description: parts.join(', '),
        tooltip:
            'Matching outputs do not prove that the programs are equivalent. ' +
            'A person must review the result.',
        icon: failed ? 'error' : incomplete ? 'warning' : 'pass'
    });
}

function mutationRow(run: VerificationRun, view: EvidenceView): DetailRow {
    const label = 'Mutation testing';
    const report = currentReport<MutationReport>(view, 'mutation');

    const unavailable = noResult(label, run, view, report);
    if (unavailable) {
        return unavailable;
    }

    const mutation = report as MutationReport;
    // Invalid mutants do not count, as in the backend's score.
    const valid = mutation.total - mutation.invalid;
    if (valid === 0) {
        return { label, description: 'no valid mutants', icon: 'warning' };
    }

    return withMockLabel(mutation.execution_mode, {
        label,
        description: `${mutation.killed}/${valid} killed`,
        tooltip:
            `Survived: ${mutation.survived}, timed out: ${mutation.timeout}, ` +
            `suspected equivalent: ${mutation.suspected_equivalent}, ` +
            `invalid (not counted): ${mutation.invalid}.\n` +
            'A surviving mutant is a deliberate bug that the tests missed.',
        icon: 'beaker'
    });
}

/** The row to show when there is no usable, current result; else undefined. */
function noResult(
    label: string,
    run: VerificationRun,
    view: EvidenceView,
    report: unknown
): DetailRow | undefined {
    if (run.status === 'running') {
        return { label, description: 'in progress', icon: 'sync' };
    }
    if (!report) {
        return { label, description: 'not run yet', icon: 'circle-outline' };
    }
    if (view.stale) {
        return {
            label,
            description: 'out of date',
            tooltip: view.stale_reasons.join('\n'),
            icon: 'warning'
        };
    }
    if (!isV1(report)) {
        return {
            label,
            description: 'unknown report format',
            tooltip: 'This run has an old report that cannot be summarised.',
            icon: 'question'
        };
    }
    // Whatever the report says, the backend does not vouch for it.
    if (view.trust?.server_generated === false) {
        return {
            label,
            description: 'not trusted',
            tooltip: 'These results were not produced by the backend\'s own ' +
                'verification, or changed afterwards.',
            icon: 'warning'
        };
    }
    // A v2 report can name a sandbox although no program ran in it.
    if (view.execution?.status === 'not_run') {
        return {
            label,
            description: 'not executed',
            tooltip: 'The backend has no record that any program ran.',
            icon: 'warning'
        };
    }
    return undefined;
}

/** The evidence report holds the final results; the others are a fallback. */
export function currentReport<T>(
    view: EvidenceView,
    kind: 'verification' | 'mutation'
): T | undefined {
    const nested = isV1(view.evidence)
        ? (view.evidence as Record<string, unknown>)[kind]
        : undefined;
    return (nested ?? view[kind] ?? undefined) as T | undefined;
}

export function isV1(report: unknown): boolean {
    return (report as { schema_version?: unknown } | null | undefined)
        ?.schema_version === '1';
}

function withMockLabel(mode: string, row: DetailRow): DetailRow {
    return mode === 'mock'
        ? {
            ...row,
            description: `MOCK: ${row.description}`,
            tooltip: `Mock result: no real program was executed.\n${row.tooltip}`
        }
        : row;
}
