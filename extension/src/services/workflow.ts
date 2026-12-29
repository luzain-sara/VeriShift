import { quotaBlocked } from './provenance';
// Sends a discovered application to the backend and runs it. No 'vscode' import.
import type { ProjectsApi } from '../api/projects';
import { ApiError } from '../api/request';
import { SourceFile } from '../models/project';
import { Scenario, WorkflowRun, WorkflowRunSummary } from '../models/workflow';
import { manifestDocument, snapshot } from './discovery';
import { JobGraph, Resource } from './jobGraph';

/** The snapshot, the input data and the manifest, as the project import takes them. */
export function uploadFiles(
    graph: JobGraph,
    resources: Resource[],
    origin: string,
    /** The folder's scenarios.json: the backend requires these inputs before acceptance. */
    declared?: string
): SourceFile[] {
    const data = resources
        .filter((item) => item.kind === 'data' && graph.inputs.includes(item.name))
        .map((item) => ({
            path: `data/${item.name}.txt`,
            content: item.text.replace(/\r\n/g, '\n')
        }));
    // Old DOS tools leave an end-of-file byte that the backend rejects.
    const source = Object.entries(snapshot(graph, resources))
        .map(([path, content]) => ({ path, content: content.replace(/\x1a\s*$/, '') }));
    return [
        ...source,
        ...data,
        ...declared === undefined ? [] : [{
            path: 'scenarios.json',
            content: declared.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n')
        }],
        {
            path: 'manifest.json',
            // No timestamp: the same files must stay the same snapshot, or
            // Preview cannot find the Python made from them.
            content: JSON.stringify(
                { ...manifestDocument(graph, resources, origin), extracted_at: undefined },
                null, 2)
        }
    ];
}

/** The fields that make a run use exactly this scenario's inputs. */
export function scenarioFields(scenario: Scenario) {
    return {
        scenario_id: scenario.id,
        datasets: scenario.datasets,
        ...scenario.absent?.length ? { absent_datasets: scenario.absent } : {}
    };
}

/** Which inputs have no file and which are empty, "" if neither: they are not the same. */
export function missingInputs(scenario: Pick<Scenario, 'datasets' | 'absent'>): string {
    const empty = Object.keys(scenario.datasets).filter((name) => scenario.datasets[name] === '');
    return [
        ...scenario.absent?.length ? [`no file at all: ${scenario.absent.join(', ')}`] : [],
        ...empty.length ? [`empty file: ${empty.join(', ')}`] : []
    ].join('; ');
}

/** The backend's limit for one snapshot (projects/ingest.py). */
export const MAX_UPLOAD_FILES = 200;

/** Stores the files and returns the backend's own reading of the workflow. */
export async function submit(
    api: ProjectsApi,
    name: string,
    files: SourceFile[]
): Promise<{ projectId: number; snapshotId: number; jobs: string[] }> {
    if (files.length > MAX_UPLOAD_FILES) {
        throw new Error(`This application has ${files.length} files; the backend takes ` +
            `${MAX_UPLOAD_FILES}. Choose fewer jobs or members.`);
    }
    const project = (await api.list()).find((item) => item.name === name)
        ?? await api.create(name);
    const { snapshot: stored } = await api.importFiles(project.id, files);
    const preview = await api.workflow(project.id, stored.id);
    if (!preview.supported || !preview.plan) {
        throw new Error('The backend cannot run this workflow: ' +
            preview.problems.slice(0, 5).join('; '));
    }
    return {
        projectId: project.id,
        snapshotId: stored.id,
        jobs: [...new Set(preview.plan.steps.map((step) => step.job_id))]
    };
}

/** The newest Python run whose candidate was made from exactly this snapshot. */
export function storedCandidate(
    runs: WorkflowRunSummary[], snapshotId: number
): WorkflowRunSummary | undefined {
    // The backend lists the newest run first.
    // A COBOL run can carry a candidate without having run it.
    return runs.find((item) => item.side === 'python' && item.has_candidate &&
        item.snapshot_id === snapshotId);
}

export async function waitForRun(
    api: ProjectsApi,
    id: number,
    update: (run: WorkflowRun) => void,
    cancelled: () => boolean = () => false,
    pollMs = 500,
    limitMs = 15 * 60_000
): Promise<WorkflowRun> {
    const end = Date.now() + limitMs;
    let failures = 0;
    for (let polls = 1; ; polls++) {
        try {
            const run = await api.workflowRun(id);
            failures = 0;
            update(run);
            if (!['queued', 'running'].includes(run.status) || cancelled() || Date.now() >= end) {
                return run;
            }
        } catch (error) {
            // A dropped connection does not stop the run, so ask again.
            const passing = error instanceof ApiError &&
                (error.kind === 'offline' || error.kind === 'timeout');
            if (!passing) {
                throw error;
            }
            if (++failures >= 3 || cancelled()) {
                throw new ApiError(error.kind,
                    `Lost contact while watching workflow run ${id}. ` +
                    `It may still be running. ${error.message}`);
            }
        }
        await new Promise((done) => setTimeout(done,
            // Most runs take about a second; a translation takes far longer.
            polls <= 20 ? pollMs : pollMs * 4));
    }
}

/** What happened, in the backend's own words. */
/** What to warn about when a run ended without completing. */
export function runFailure(run: WorkflowRun, withheld = false): string | undefined {
    if (['completed', 'queued', 'running'].includes(run.status)) {
        return undefined;
    }
    return (quotaBlocked(run.error_code) ? 'Quota blocked. ' : '') +
        `Workflow run ${run.id} ${run.status}` +
        (run.error_code ? ` (${run.error_code}).` : '.') +
        (run.side === 'python' && !run.candidate_sha256 ? ' No Python was produced.' : '') +
        (withheld && run.status === 'failed' ? ' An input was withheld: the original may ' +
            'fail this way too. Compare with COBOL to see whether they behave alike.' : '');
}

export function runReport(run: WorkflowRun): string {
    const lines = [
        `Workflow run ${run.id}: ${run.side} side, ${run.status}` +
        (run.error_code ? ` (${run.error_code})` : ''),
        `Ran in: ${run.environment}. This is not a z/OS result.`
    ];
    if (['queued', 'running'].includes(run.status)) {
        lines.push('Stopped watching: the run goes on in the backend.');
    }
    // The origin says what was asked for; only a candidate says Python exists.
    if (run.side === 'python' && run.candidate_sha256) {
        if (run.origin) {
            lines.push('Python: ' + (run.origin === 'generated'
                ? 'generated by the backend model'
                : `${run.origin}, not generated by the model`));
        }
        lines.push(`Candidate: ${run.candidate_sha256}`);
    } else if (run.side === 'python') {
        lines.push(['queued', 'running'].includes(run.status)
            ? 'Python: none yet' : `Python: none was produced (run ${run.status})`);
    }
    if (run.status === 'completed') {
        lines.push('Comparison: not compared with the other side. ' +
            '"completed" means the programs ran, not that the outputs match.');
    }
    for (const problem of run.problems ?? []) {
        lines.push(`Problem: ${typeof problem === 'string' ? problem : JSON.stringify(problem)}`);
    }
    for (const step of run.steps) {
        lines.push('', `${step.job}.${step.step} (${step.program}): ${step.status}` +
            (step.state === step.status ? '' : ` / ${step.state}`) +
            (step.rc === null ? '' : ` rc=${step.rc}`) +
            (step.execution_mode === 'mock' ? ' [MOCK, not executed in the sandbox]' : '') +
            (step.reason ? ` - ${step.reason}` : ''));
        for (const [label, text] of [['stdout', step.stdout], ['stderr', step.stderr],
            ...Object.entries(step.outputs)]) {
            if (text) {
                lines.push(`  ${label}:`, ...text.trimEnd().split('\n').map((line) => `    ${line}`));
            }
        }
    }
    return lines.join('\n') + '\n';
}
