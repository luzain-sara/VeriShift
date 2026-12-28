// Sends a discovered application to the backend and runs it. No 'vscode' import.
import type { ProjectsApi } from '../api/projects';
import { SourceFile } from '../models/project';
import { WorkflowRun } from '../models/workflow';
import { manifestDocument, snapshot } from './discovery';
import { JobGraph, Resource } from './jobGraph';

/** The snapshot, the input data and the manifest, as the project import takes them. */
export function uploadFiles(
    graph: JobGraph,
    resources: Resource[],
    origin: string
): SourceFile[] {
    const data = resources
        .filter((item) => item.kind === 'data' && graph.inputs.includes(item.name))
        .map((item) => ({
            path: `data/${item.name}.txt`,
            content: item.text.replace(/\r\n/g, '\n')
        }));
    return [
        ...Object.entries(snapshot(graph, resources))
            .map(([path, content]) => ({ path, content })),
        ...data,
        {
            path: 'manifest.json',
            content: JSON.stringify(manifestDocument(graph, resources, origin), null, 2)
        }
    ];
}

/** Stores the files and returns the backend's own reading of the workflow. */
export async function submit(
    api: ProjectsApi,
    name: string,
    files: SourceFile[]
): Promise<{ projectId: number; snapshotId: number; jobs: string[] }> {
    const project = (await api.list()).find((item) => item.name === name)
        ?? await api.create(name);
    const { snapshot: stored } = await api.importFiles(project.id, files);
    const preview = await api.workflow(project.id, stored.id);
    if (!preview.supported || !preview.plan) {
        throw new Error('The backend cannot run this workflow: ' +
            preview.issues.slice(0, 5).map((item) =>
                `${item.path ? `${item.path}:${item.line} ` : ''}${item.message}`)
                .join('; '));
    }
    return {
        projectId: project.id,
        snapshotId: stored.id,
        jobs: preview.plan.jobs.map((job) => job.name)
    };
}

export async function waitForRun(
    api: ProjectsApi,
    id: number,
    update: (run: WorkflowRun) => void,
    cancelled: () => boolean = () => false,
    pollMs = 2000
): Promise<WorkflowRun> {
    for (;;) {
        const run = await api.workflowRun(id);
        update(run);
        if (!['queued', 'running'].includes(run.status) || cancelled()) {
            return run;
        }
        await new Promise((done) => setTimeout(done, pollMs));
    }
}

/** What happened, in the backend's own words. */
export function runReport(run: WorkflowRun): string {
    const lines = [
        `Workflow run ${run.id}: ${run.lane} lane, ${run.status}` +
        (run.error_code ? ` (${run.error_code})` : ''),
        `Ran in: ${run.environment}. This is not a z/OS result.`
    ];
    if (run.candidate_sha256) {
        lines.push(`Candidate: ${run.candidate_sha256}`);
    }
    for (const step of run.steps) {
        lines.push('', `${step.job}.${step.step} (${step.program}): ${step.state}` +
            (step.rc === null ? '' : ` rc=${step.rc}`) +
            (step.execution_mode === 'mock' ? ' [MOCK, not executed in the sandbox]' : '') +
            (step.reason ? ` - ${step.reason}` : ''));
        for (const [label, text] of [['stdout', step.stdout], ['stderr', step.stderr],
            ...step.outputs.map((out) => [out.dsn, out.content])]) {
            if (text) {
                lines.push(`  ${label}:`, ...text.trimEnd().split('\n').map((line) => `    ${line}`));
            }
        }
    }
    return lines.join('\n') + '\n';
}
