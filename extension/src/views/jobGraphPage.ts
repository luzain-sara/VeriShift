// The dependency graph and extraction manifest as a page. No 'vscode' import.
import { conditionText } from '../services/jcl';
import { JobGraph, manifest } from '../services/jobGraph';

const escape = (text: string) => text.replace(/[&<>"']/g,
    (character) => `&#${character.charCodeAt(0)};`);

/** A button that asks the extension to open a file. */
const link = (label: string, location: string | undefined) => location
    ? `<button class="file" data-open="${escape(location)}">${escape(label)}</button>`
    : `<span class="missing">${escape(label)} (not found)</span>`;

export function jobGraphHtml(graph: JobGraph, origin: string, nonce: string): string {
    const jobs = graph.jobs.map((job) => {
        const incoming = graph.links.filter((item) => item.to === job.name)
            .map((item) => `<div class="edge">&#8595; from ${escape(item.from)} through ` +
                `<b>${escape(item.dataset)}</b> <span class="tag">inferred from JCL</span></div>`)
            .join('');
        const programs = job.programs.map((program) => `<li>Program ${
            program.status === 'utility'
                ? `${escape(program.name)} <span class="tag">system utility</span>`
                : link(program.name, program.location)}${
            program.copybooks.map((copybook) =>
                `<div class="copy">copybook ${link(copybook.name, copybook.location)}</div>`)
                .join('')}</li>`).join('');
        const datasets = [...new Set(job.steps.flatMap((step) => step.dds)
            .map((dd) => dd.dsn).filter((dsn): dsn is string => !!dsn))];
        const note = (step: string, text: string) =>
            `<div class="edge">Step <b>${escape(step)}</b> ${text}</div>`;
        const conditions = job.steps.flatMap((step) => [
            ...step.cond ? [note(step.name, `is conditional, COND=${escape(step.cond)}: ` +
                escape(conditionText(step.cond) ?? 'NOT UNDERSTOOD'))] : [],
            ...step.when ? [note(step.name, `is inside ${escape(step.when.join(' and '))} ` +
                '<span class="missing">(IF is not supported)</span>')] : [],
            ...step.dds.filter((dd) => dd.inline !== undefined).map((dd) =>
                note(step.name, `reads ${dd.inline} lines of in-stream data on DD ` +
                    `${escape(dd.name)}, kept inside the JCL`))
        ]).join('');
        return `${incoming}<section><h2>${link(job.name, job.location)}</h2>` +
            `<ul>${programs}</ul>` + conditions +
            (datasets.length
                ? `<div class="data">Datasets: ${datasets.map(escape).join(', ')}</div>` : '') +
            '</section>';
    }).join('');
    const rows = manifest(graph).map((entry) =>
        `<tr><td>${escape(entry.resource)}</td><td>${entry.type}</td>` +
        `<td class="${entry.status === 'Missing' ? 'missing' : ''}">${entry.status}</td></tr>`)
        .join('');
    return `<!DOCTYPE html><html><head><meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}';">
<style nonce="${nonce}">
body { font-family: var(--vscode-font-family); padding: 0 16px 24px; }
section { border: 1px solid var(--vscode-panel-border); border-radius: 6px; padding: 0 12px 10px; margin: 6px 0; }
h2 { font-size: 1.1em; } ul { padding-left: 18px; }
.edge { margin: 6px 0 6px 18px; } .copy { margin-left: 16px; }
.tag { font-size: .85em; opacity: .75; border: 1px solid var(--vscode-panel-border); border-radius: 4px; padding: 0 4px; }
.data, .note { opacity: .75; } .missing { color: var(--vscode-errorForeground); }
button.file { background: none; border: 0; padding: 0; font: inherit; color: var(--vscode-textLink-foreground); cursor: pointer; }
.main { background: var(--vscode-button-background); color: var(--vscode-button-foreground); border: 0; border-radius: 4px; padding: 6px 14px; cursor: pointer; }
table { border-collapse: collapse; } td, th { border: 1px solid var(--vscode-panel-border); padding: 3px 10px; text-align: left; }
</style></head><body>
<h1>Mainframe job dependency graph</h1>
<p class="note">Source: ${escape(origin)}. Job order is inferred from which job writes a dataset another reads.
No scheduler definitions were read. Nothing on this page was executed.
This is a preview: the workflow the backend parses and validates is authoritative.</p>
${jobs || '<p>No jobs were found.</p>'}
${graph.unresolved.length ? `<h2>Unresolved</h2><ul class="missing">${
        graph.unresolved.map((item) => `<li>${escape(item)}</li>`).join('')}</ul>` : ''}
<h2>Extraction manifest</h2>
<table><tr><th>Resource</th><th>Type</th><th>Status</th></tr>${rows}</table>
<p><button class="main" data-action="extract">Extract to workspace</button>
<button class="main" data-action="run">Run original COBOL on the backend</button>
<button class="main" data-action="modernize">Modernize with Gemini</button>
<button class="main" data-action="preview">Preview modernized Python</button>
<button class="main" data-action="compare">Compare with COBOL</button>
<button class="main" data-action="candidates">Candidates and judgement</button></p>
<script nonce="${nonce}">
const vscode = acquireVsCodeApi();
document.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (!button) { return; }
    vscode.postMessage(button.dataset.action
        ? { action: button.dataset.action } : { open: button.dataset.open });
});
</script></body></html>`;
}
