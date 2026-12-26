// Builds the evidence page as Markdown. No 'vscode' import: only plain data.
import {
    EvidenceReport,
    EvidenceView,
    ExtractedRule,
    MutationReport,
    Review,
    VerificationReport,
    VerificationRun
} from '../models/run';
import { findings } from '../services/findings';
import { currentReport, describeRun, isV1 } from './runDetails';

const MAX_DIFFS_PER_CASE = 20;
// Internal bookkeeping of the backend (pipeline/review.py), not a limitation.
const SUITE_BINDING = /^Input-suite SHA256: /;

export function evidenceMarkdown(
    run: VerificationRun,
    view: EvidenceView,
    reviews: Review[],
    extracted: ExtractedRule[] = []
): string {
    const verification =
        currentReport<VerificationReport>(view, 'verification');
    const mutation = currentReport<MutationReport>(view, 'mutation');
    const evidence = isV1(view.evidence)
        ? view.evidence as EvidenceReport
        : undefined;
    const summary = describeRun(run, view)
        .filter((row) => row.shows === 'evidence')
        .map((row) => `- **${row.label}:** ${escape(row.description ?? '')}`);

    const lines = [
        `# ${escape(run.name)} (run ${run.id})`,
        '',
        `Status: **${run.status}**`,
        ''
    ];
    if (run.progress?.message) {
        lines.push(`Last message: ${escape(run.progress.message)}`, '');
    }
    if (view.stale) {
        lines.push(
            '> **Out of date.** The results below belong to a different ' +
            `Python candidate. ${escape(view.stale_reasons.join('; '))}`,
            ''
        );
    }
    if ([verification, mutation].some((r) => r?.execution_mode === 'mock')) {
        lines.push('> **Mock result.** No real program was executed.', '');
    }
    if (view.execution?.status === 'not_run' && verification) {
        lines.push(
            '> **Not executed.** The backend has no record that any program ' +
            'ran. The entries below are not test results.',
            ''
        );
    }
    lines.push(
        ...summary,
        '',
        'Matching outputs do not prove that the programs are equivalent. ' +
        'A person must review the result.',
        ''
    );

    if (isV1(verification) && view.execution?.status !== 'not_run') {
        lines.push(...section(
            'Key findings',
            findings((verification as VerificationReport).cases, run.test_cases),
            (finding) => `**${escape(finding.testCaseId)}**: ` +
                escape(finding.problems.join(' '))));
    }
    if (isV1(verification)) {
        lines.push(...verificationSection(verification as VerificationReport));
    }
    if (isV1(mutation)) {
        lines.push(...mutationSection(mutation as MutationReport));
    }

    lines.push(...section('Generated tests', evidence?.generated_tests, (t) =>
        `**${escape(t.id)}**: ${t.accepted ? 'accepted' : 'not accepted'}. ` +
        escape(t.reason)));
    lines.push(...section('Business rules', run.business_rules, (rule) =>
        `**${escape(rule.id ?? '?')}** ${escape(rule.description ?? '')}` +
        (rule.cobol_lines?.length
            ? ` (COBOL lines ${escape(rule.cobol_lines.join('-'))})`
            : '')));
    lines.push(...section(
        'Rules read from the COBOL (not reviewed)',
        extracted,
        (rule) => `**${escape(rule.id)}** ${escape(rule.kind)}` +
            (rule.condition_text ? `: ${escape(rule.condition_text)}` : '') +
            sourceReference(rule)));
    lines.push(...section(
        'Unsupported COBOL',
        evidence?.unsupported_constructs,
        (item) => `${escape(item.construct)}` +
            (item.line ? ` (line ${item.line})` : '') +
            (item.note ? `: ${escape(item.note)}` : '')));
    lines.push(...section(
        'Limitations',
        evidence?.limitations.filter((item) => !SUITE_BINDING.test(item)),
        escape));
    lines.push(...section('Review history', reviews, (review) =>
        `**${review.decision}** by ${escape(review.reviewer)}, ` +
        escape(review.created_at) +
        (review.comment ? `: ${escape(review.comment)}` : '')));

    return lines.join('\n');
}

function sourceReference(rule: ExtractedRule): string {
    const places = rule.source_refs?.length
        ? rule.source_refs.map((ref) =>
            `${ref.path} lines ${ref.start_line}-${ref.end_line}`)
        : rule.lines?.length
            ? [`lines ${rule.lines[0]}-${rule.lines[rule.lines.length - 1]}`]
            : [];
    return places.length ? ` (${escape(places.join(', '))})` : '';
}

function verificationSection(report: VerificationReport): string[] {
    const lines = [
        '## Test cases',
        '',
        '| Test | Origin | Result |',
        '|---|---|---|',
        ...report.cases.map((item) =>
            `| ${escape(item.test_case_id)} | ${escape(item.origin)} ` +
            `| ${escape(item.verdict)} |`),
        ''
    ];

    for (const item of report.cases) {
        if (item.verdict === 'match') {
            continue;
        }
        lines.push(`### ${escape(item.test_case_id)}: ${escape(item.verdict)}`, '');
        for (const diff of item.diffs.slice(0, MAX_DIFFS_PER_CASE)) {
            const where = diff.line ? `, line ${diff.line}` : '';
            lines.push(
                `${escape(diff.channel)}${where}:`,
                '',
                ...codeBlock(
                    `COBOL:  ${diff.expected}\nPython: ${diff.actual}`),
                ''
            );
        }
        if (item.diffs.length > MAX_DIFFS_PER_CASE) {
            const more = item.diffs.length - MAX_DIFFS_PER_CASE;
            lines.push(`${more} more differences are not shown.`, '');
        }
        for (const [name, stderr] of [
            ['COBOL', item.cobol.stderr],
            ['Python', item.python.stderr]
        ]) {
            if (stderr) {
                lines.push(`${name} error output:`, '',
                    ...codeBlock(stderr), '');
            }
        }
    }
    return lines;
}

function mutationSection(report: MutationReport): string[] {
    return section(
        'Mutants that were not caught',
        report.mutants.filter((mutant) =>
            mutant.status !== 'killed' && mutant.status !== 'invalid'),
        (mutant) =>
            `**${escape(mutant.id)}** ${escape(mutant.status)}, ` +
            `Python line ${mutant.line}: ${escape(mutant.description)}` +
            (mutant.rule_ids.length
                ? ` (${escape(mutant.rule_ids.join(', '))})`
                : ''));
}

function section<T>(
    title: string,
    items: T[] | null | undefined,
    line: (item: T) => string
): string[] {
    return items?.length
        ? [`## ${title}`, '', ...items.map((item) => `- ${line(item)}`), '']
        : [];
}

/** Run data is shown as text: it must not become Markdown, links or HTML. */
function escape(text: string): string {
    return String(text)
        .replace(/[\\`*_{}[\]<>()#+\-.!|~&:]/g, '\\$&')
        .replace(/\s+/g, ' ');
}

function codeBlock(text: string): string[] {
    // The fence must be longer than any run of backticks in the text.
    const longest = Math.max(
        2, ...[...text.matchAll(/`+/g)].map((match) => match[0].length));
    const fence = '`'.repeat(longest + 1);
    return [`${fence}text`, text, fence];
}
