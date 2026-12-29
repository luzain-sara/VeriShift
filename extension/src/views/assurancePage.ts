// The Assurance panel's HTML and log lines. No 'vscode' import.
import {
    EvidenceView,
    MutationReport,
    TestProposals,
    VerificationReport,
    VerificationRun
} from '../models/run';
import { environmentLabel } from '../services/deploymentReport';
import { currentReport, DetailRow, describeRun } from './runDetails';

export type AssuranceAction = 'accept' | 'edit' | 'reject' | 'studio' | 'save' |
    'rerun' | 'suggest' | 'trace' | 'repair' | 'versions';

const escape = (text: string) => text.replace(/[&<>"']/g,
    (c) => `&#${c.charCodeAt(0)};`);

/** A page with one sentence: no scripts, nothing to click. */
export function messageHtml(text: string): string {
    return '<!DOCTYPE html><meta http-equiv="Content-Security-Policy" ' +
        `content="default-src 'none'"><p>${escape(text)}</p>`;
}

/** The same rows as the sidebar, so the two never disagree. */
function results(run: VerificationRun, view: EvidenceView) {
    return describeRun(run, view).filter((row) => row.shows === 'evidence');
}

export function logLines(run: VerificationRun, view: EvidenceView): string[] {
    return [
        `[Run ${run.id}] ${run.name}: ${run.status}`,
        ...results(run, view).map((row) => `[${row.label}] ${row.description}`)
    ];
}

/** A result counts only when the sidebar row reports one. */
function current(run: VerificationRun, view: EvidenceView) {
    const rows = results(run, view);
    const says = (label: string, word: string) => rows
        .find((row) => row.label === label)?.description?.includes(word);
    const verification = currentReport<VerificationReport>(view, 'verification');
    const mutation = currentReport<MutationReport>(view, 'mutation');
    return {
        rows,
        verification: says('Verification', 'matched')
            ? verification : undefined,
        mutation: says('Mutation testing', 'killed') ? mutation : undefined
    };
}

const percent = (part: number, whole: number) =>
    Math.round(100 * part / whole);

const button = (action: AssuranceAction, label: string, style = '') =>
    `<button data-action="${action}" class="${style}">${label}</button>`;

const badge = (text: string, tone: 'good' | 'warn' | 'bad') =>
    `<span class="badge ${tone}">${escape(text)}</span>`;

const card = (title: string, corner: string, body: string, style = '') =>
    `<section class="${style}"><header><h3>${title}</h3>${corner}</header>` +
    `${body}</section>`;

/** The average of the two results. Shown only when both are current. */
function scoreRing(
    verification?: VerificationReport,
    mutation?: MutationReport
): string {
    if (!verification || !mutation) {
        return '';
    }
    const matched = percent(verification.matched, verification.total);
    const killed = percent(mutation.killed, mutation.total - mutation.invalid);
    const score = Math.round((matched + killed) / 2);
    const mock = verification.execution_mode === 'mock' ||
        mutation.execution_mode === 'mock';
    const about = `${mock ? 'MOCK ' : ''}Assurance score ${score}%: ` +
        `the average of verification ${matched}% and mutation ${killed}%. ` +
        'It is not a proof that the programs are equivalent.';
    // A circle of radius 18 is 113 long.
    return `<div class="score" tabindex="0" role="img" title="${about}"
 aria-label="${about}"><svg width="52" height="52" viewBox="0 0 44 44">
<circle class="ring" cx="22" cy="22" r="18"/>
<circle class="ring done" cx="22" cy="22" r="18" transform="rotate(-90 22 22)"
 stroke-dasharray="${Math.round(113 * score / 100)} 113"/>
<text x="22" y="26" text-anchor="middle">${score}%</text></svg></div>`;
}

/** One line; clicking it opens the comparison of every case. */
function verificationCard(
    description: string,
    report?: VerificationReport
): string {
    if (!report) {
        return `<div class="verification"><h3>Verification</h3>
<span>${escape(description)}</span></div>`;
    }
    const passed = report.matched === report.total;
    const mock = report.execution_mode === 'mock' ? 'MOCK: ' : '';
    return `<button class="verification" data-action="trace"
 title="View the comparison trace of all ${report.total} cases">
<h3>Verification</h3>${badge(
        `${mock}${report.matched} out of ${report.total} passed`,
        passed ? 'good' : 'bad')}</button>`;
}

function mutationCard(description: string, report?: MutationReport): string {
    const rerun = button('rerun', 'Re-run Verification', 'small');
    if (!report) {
        return card('Mutation testing', rerun, `<p>${escape(description)}</p>`);
    }
    const counted = report.mutants.filter((m) => m.status !== 'invalid');
    const width = 100 / Math.max(counted.length, 1);
    // SVG attributes, because the CSP blocks style attributes.
    const bar = counted.map((mutant, index) =>
        `<rect class="${mutant.status === 'killed' ? 'done' : 'rest'}" ` +
        `x="${index * width}%" width="${width - 1}%" height="8"/>`).join('');
    const rows = report.mutants.map((mutant) => `<tr>
<td class="dim" title="${escape(mutant.id)}">${escape(mutant.id.slice(0, 6))}</td>
<td><code>${escape(mutant.description)}</code></td>
<td>${badge(mutant.status,
        mutant.status === 'killed' ? 'good' : 'warn')}</td></tr>`).join('');
    const valid = report.total - report.invalid;
    return card('Mutation testing', rerun,
        `<p>${escape(description)} (${percent(report.killed, valid)}%)</p>
<svg width="100%" height="8">${bar}</svg>
<table>${rows}</table>`);
}

function testsCard(report?: MutationReport): string {
    const survivor = report?.mutants.find((m) => m.status === 'survived');
    if (!report || !survivor) {
        return '';
    }
    return card('Targeted tests', '',
        `<p>${report.survived} surviving mutant(s). Line ${survivor.line}:
<code>${escape(survivor.description)}</code></p>
${button('suggest', 'Suggest Targeted Tests', 'main')}`, 'focus');
}

function reviewCard(view: EvidenceView, rows: DetailRow[]): string {
    const found = view.stale ? undefined
        : currentReport<VerificationReport>(view, 'verification');
    // Offered only when a difference was actually observed.
    const repair = found && found.total > found.matched
        ? button('repair', 'Repair...', 'main') : '';
    const decision = rows.find((row) => row.label === 'Acceptance');
    const eligible = view.trust?.approval_eligible;
    // A rejection has no sidebar row, so it is read from the backend here.
    const state = view.acceptance?.human_decision === 'reject'
        ? badge('rejected', 'bad')
        : decision
        ? badge(decision.description ?? '',
            decision.icon === 'verified' ? 'good' : 'warn')
        : view.trust
            ? badge(eligible ? 'ready for review' : 'blocked',
                eligible ? 'good' : 'warn')
            : '';
    // Only a refusal needs words; the badge says the rest.
    const reasons = eligible === false
        ? `<p>${escape(view.trust?.approval_blockers.join(' ') ?? '')}</p>`
        : '';
    return card('Review &amp; approval', state,
        `${reasons}
${button('accept', '&#10003; Accept', 'good')}${button('edit', 'Edit')}
${button('reject', '&#10007; Reject', 'bad')}
${repair}${button('versions', 'Versions...')}`);
}

export function assuranceHtml(
    run: VerificationRun,
    view: EvidenceView,
    nonce: string,
    environment?: string
): string {
    const { rows, verification, mutation } = current(run, view);
    const said = (label: string) =>
        rows.find((row) => row.label === label)?.description ?? '';
    const name = programName(run);

    return `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}'">
<style nonce="${nonce}">
body { padding: 0 10px 10px; color: var(--vscode-foreground); }
h2 { font-size: 13px; margin: 10px 0 2px; }
h3 { font-size: 11px; margin: 0; text-transform: uppercase; }
p { margin: 5px 0; }
.dim { opacity: .7; font-size: 11px; }
section { margin-top: 8px; padding: 8px 10px; border-radius: 6px;
 border: 1px solid var(--vscode-panel-border);
 background: var(--vscode-editorWidget-background); }
section.focus { border-color: var(--vscode-charts-purple); }
header { display: flex; flex-wrap: wrap; gap: 4px;
 justify-content: space-between; align-items: center; }
.top { display: flex; gap: 8px; margin-top: 8px; }
.score, .verification { border: 1px solid var(--vscode-panel-border);
 background: var(--vscode-editorWidget-background); border-radius: 6px; }
.score { flex: none; padding: 6px; display: flex; }
.score text { fill: var(--vscode-foreground); font-size: 11px; }
.verification { flex: 1; margin: 0; padding: 0 10px; display: flex;
 flex-wrap: wrap; gap: 4px; align-items: center;
 justify-content: space-between; color: var(--vscode-foreground);
 font-family: inherit; text-align: left; }
button.verification:hover { border-color: var(--vscode-focusBorder); }
.ring { fill: none; stroke: var(--vscode-panel-border); stroke-width: 5; }
.ring.done { stroke: var(--vscode-testing-iconPassed); }
rect.done { fill: var(--vscode-testing-iconPassed); }
rect.rest { fill: var(--vscode-editorWarning-foreground); }
.badge, .chip { display: inline-block; padding: 1px 6px; border-radius: 4px;
 font-size: 11px; border: 1px solid currentColor; }
.chip { margin: 0 4px 4px 0; }
.badge.good, .chip.good { color: var(--vscode-testing-iconPassed); }
.badge.warn { color: var(--vscode-editorWarning-foreground); }
.badge.bad, .chip.bad { color: var(--vscode-errorForeground); }
table { width: 100%; margin-top: 6px; border-collapse: collapse; }
td { padding: 2px 4px 2px 0; font-size: 11px; vertical-align: top; }
a { color: var(--vscode-textLink-foreground); }
button { margin: 4px 4px 0 0; padding: 4px 12px; border-radius: 4px;
 border: 1px solid var(--vscode-descriptionForeground); cursor: pointer;
 color: var(--vscode-button-secondaryForeground);
 background: var(--vscode-button-secondaryBackground); }
button.good { color: var(--vscode-testing-iconPassed); border-color: currentColor; }
button.bad { color: var(--vscode-errorForeground); border-color: currentColor; }
button.small { margin: 0; padding: 2px 8px; font-size: 11px; }
button.wide { width: 100%; margin-top: 8px; }
/* A light tint of each one's own colour. */
.badge.good, .badge.warn, .badge.bad, button.good, button.bad {
 background: color-mix(in srgb, currentColor 15%, transparent); }
button.main { color: var(--vscode-button-foreground);
 background: var(--vscode-button-background); border-color: transparent; }
</style></head><body>
<h2>${escape(name)}.CBL &rarr; ${escape(name.toLowerCase())}.py</h2>
<p class="dim">Run ${run.id}: ${escape(run.name)} &middot; ${escape(run.status)}${environment
    ? `<br><span title="${escape(environmentLabel(environment))}">` +
        `Mainframe: ${escape(environment)}</span>`
    : ''}</p>
<div class="top">${scoreRing(verification, mutation)}
${verificationCard(said('Verification'), verification)}</div>
${mutationCard(said('Mutation testing'), mutation)}
${testsCard(mutation)}
${reviewCard(view, rows)}
${button('studio', 'Open Detailed Analysis in Studio &#8599;', 'wide main')}
${button('save', 'Save Files to Workspace', 'wide')}
<script nonce="${nonce}">
const vscode = acquireVsCodeApi();
for (const item of document.querySelectorAll('[data-action]')) {
  item.addEventListener('click', (event) => {
    event.preventDefault();
    vscode.postMessage(item.dataset.action);
  });
}
</script></body></html>`;
}

/** A file name from PROGRAM-ID, safe to create. */
export function programName(run: VerificationRun): string {
    const id = /PROGRAM-ID\.\s*([A-Za-z0-9-]{1,30})/i
        .exec(run.cobol_source ?? '')?.[1];
    return id?.toUpperCase() ?? `RUN-${run.id}`;
}

/** The suggested tests as a page a person can read. */
export function proposalReport(run: number, answer: TestProposals): string {
    const mock = answer.execution_mode === 'mock' ? 'MOCK: ' : '';
    return [
        `# ${mock}Suggested tests for run ${run}`,
        '',
        'These have NOT been run and have not been added to the run.',
        ...answer.proposals.map((proposal, index) => [
            '',
            `## Suggestion ${index + 1}`,
            ...proposal.rationale.map((reason) => `- ${reason}`),
            '',
            '```json',
            JSON.stringify(proposal.test_case, null, 2),
            '```'
        ].join('\n'))
    ].join('\n') + '\n';
}
