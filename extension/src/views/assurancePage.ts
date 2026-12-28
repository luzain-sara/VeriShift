// The Assurance panel's HTML and log lines. No 'vscode' import.
import { EvidenceView, MutationReport, VerificationRun } from '../models/run';
import { environmentLabel } from '../services/deploymentReport';
import { currentReport, describeRun } from './runDetails';

export type AssuranceAction = 'accept' | 'edit' | 'reject' | 'studio' | 'save';

const escape = (text: string) => text.replace(/[&<>"']/g,
    (c) => `&#${c.charCodeAt(0)};`);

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

/** Killed out of the mutants that count, when the row reports a score. */
function score(run: VerificationRun, view: EvidenceView) {
    const row = results(run, view).find((r) => r.label === 'Mutation testing');
    const report = currentReport<MutationReport>(view, 'mutation');
    if (!report || !row?.description?.includes('killed')) {
        return undefined;
    }
    const valid = report.total - report.invalid;
    return { percent: Math.round(100 * report.killed / valid),
        survived: report.survived };
}

export function assuranceHtml(
    run: VerificationRun,
    view: EvidenceView,
    nonce: string,
    environment?: string
): string {
    const mutation = score(run, view);
    const rows = results(run, view).map((row) => `
<section><h3>${escape(row.label)}</h3>
<p>${escape(row.description ?? '')}</p>${
    row.label === 'Mutation testing' && mutation
        // An SVG width, because the CSP blocks style attributes.
        ? `<svg width="100%" height="8"><rect class="rest" width="100%" height="8"/><rect class="done" width="${mutation.percent}%" height="8"/></svg>
<p>${mutation.percent}% &middot; ${mutation.survived} surviving</p>`
        : ''}</section>`).join('');
    const button = (action: AssuranceAction, label: string, main = false) =>
        `<button data-action="${action}"${main ? ' class="main"' : ''}>` +
        `${label}</button>`;

    return `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}'">
<style nonce="${nonce}">
body { padding: 0 14px; color: var(--vscode-foreground); }
h2 { font-size: 12px; text-transform: uppercase; }
h3 { font-size: 13px; margin: 8px 0 0; }
p { margin: 4px 0; }
section { border-bottom: 1px solid var(--vscode-panel-border); }
.rest { fill: var(--vscode-editorWarning-foreground); }
.done { fill: var(--vscode-testing-iconPassed); }
button { margin: 4px 4px 0 0; padding: 4px 14px; border: 0; cursor: pointer;
 color: var(--vscode-button-secondaryForeground);
 background: var(--vscode-button-secondaryBackground); }
button.main { width: 100%; margin-top: 14px;
 color: var(--vscode-button-foreground);
 background: var(--vscode-button-background); }
</style></head><body>
<h2>VeriShift Assurance</h2>
<p>${escape(run.name)} (run ${run.id})</p>
${environment
    ? `<p>Mainframe: ${escape(environmentLabel(environment))}</p>` : ''}
${rows}
<h3>Review</h3>
${button('accept', 'Accept')}${button('edit', 'Edit')}${button('reject', 'Reject')}
${button('studio', 'Open Detailed Analysis in Studio', true)}
${button('save', 'Save Files to Workspace')}
<p>Matching outputs do not prove that the programs are equivalent.</p>
<script nonce="${nonce}">
const vscode = acquireVsCodeApi();
for (const button of document.querySelectorAll('button')) {
  button.addEventListener('click', () => vscode.postMessage(button.dataset.action));
}
</script></body></html>`;
}

/** A file name from PROGRAM-ID, safe to create. */
export function programName(run: VerificationRun): string {
    const id = /PROGRAM-ID\.\s*([A-Za-z0-9-]{1,30})/i
        .exec(run.cobol_source ?? '')?.[1];
    return id?.toUpperCase() ?? `RUN-${run.id}`;
}
