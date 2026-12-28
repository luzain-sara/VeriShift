// Collects JCL, COBOL and copybooks from a folder or from the mainframe.
import { readFileSync, readdirSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';
import * as path from 'node:path';
import { datasetKind } from './copybooks';
import { JobGraph, Resource, manifest } from './jobGraph';

const EXTENSIONS: { [extension: string]: Resource['kind'] } = {
    '.jcl': 'jcl', '.cbl': 'cobol', '.cob': 'cobol', '.cobol': 'cobol',
    '.cpy': 'copybook', '.copy': 'copybook'
};
const MAX_FILES = 500;

export function fromFolder(root: string): Resource[] {
    const found: Resource[] = [];
    const walk = (folder: string, depth: number) => {
        for (const entry of readdirSync(folder, { withFileTypes: true })) {
            const full = path.join(folder, entry.name);
            if (entry.isDirectory()) {
                // Extracted copies would be discovered twice.
                if (depth < 8 && !/^(\..*|node_modules|modernization)$/.test(entry.name)) {
                    walk(full, depth + 1);
                }
                continue;
            }
            const extension = path.extname(entry.name).toLowerCase();
            // Input data is data/<DATASET NAME>.txt.
            const kind = extension === '.txt' && path.basename(folder) === 'data'
                ? 'data' : EXTENSIONS[extension];
            if (!entry.isFile() || !kind) {
                continue;
            }
            if (found.length >= MAX_FILES) {
                throw new Error(`More than ${MAX_FILES} files; choose a smaller folder.`);
            }
            found.push({
                kind,
                name: path.parse(entry.name).name.toUpperCase(),
                location: full,
                text: readFileSync(full, 'utf8')
            });
        }
    };
    walk(root, 0);
    return found;
}

/** A member's kind: its library's, except JCL kept in a source library. */
export function memberKind(dataset: string, text: string): Resource['kind'] {
    const type = datasetKind(dataset);
    if (type === 'copybook' || type === 'jcl') {
        return type;
    }
    if (/^\/\/\S*\s+(JOB|EXEC|DD|PROC)\b/im.test(text)) {
        return 'jcl';
    }
    return type === 'program' ? 'cobol' : 'data';
}

export interface MemberSource {
    datasets(): Promise<{ names: string[]; truncated: boolean }>;
    members(dataset: string): Promise<{ names: string[]; truncated: boolean }>;
    member(dataset: string, member: string): Promise<string>;
}

/**
 * Reads the chosen members, or else those of every dataset whose name says it
 * holds source or JCL.
 */
export async function fromMainframe(
    api: MemberSource,
    progress: (message: string) => void = () => {},
    cancelled: () => boolean = () => false,
    chosen?: { dataset: string; member: string }[]
): Promise<{ resources: Resource[]; warnings: string[] }> {
    const warnings: string[] = [];
    const wanted: { dataset: string; member: string }[] = [...chosen ?? []];
    const datasets = chosen ? { names: [], truncated: false } : await api.datasets();
    if (datasets.truncated) {
        warnings.push('The backend shortened the dataset list.');
    }
    for (const dataset of datasets.names) {
        if (datasetKind(dataset) === 'other') {
            continue;
        }
        try {
            const members = await api.members(dataset);
            if (members.truncated) {
                warnings.push(`${dataset}: the member list was shortened.`);
            }
            wanted.push(...members.names.map((member) => ({ dataset, member })));
        } catch (error) {
            warnings.push(`${dataset}: ${(error as Error).message}`);
        }
    }
    if (wanted.length > MAX_FILES) {
        warnings.push(`Only the first ${MAX_FILES} of ${wanted.length} members were read.`);
        wanted.length = MAX_FILES;
    }
    const resources: Resource[] = [];
    let next = 0;
    // A few at a time: quick, without flooding the mainframe.
    await Promise.all(Array.from({ length: 4 }, async () => {
        while (next < wanted.length && !cancelled()) {
            const { dataset, member } = wanted[next++];
            const location = `${dataset}(${member})`;
            progress(location);
            try {
                const text = await api.member(dataset, member);
                resources.push({
                    kind: memberKind(dataset, text), name: member.toUpperCase(), location, text
                });
            } catch (error) {
                warnings.push(`${location}: ${(error as Error).message}`);
            }
        }
    }));
    resources.sort((a, b) => a.location.localeCompare(b.location));
    return { resources, warnings };
}

const FOLDERS = {
    jcl: ['jcl', '.jcl'], cobol: ['cobol', '.cbl'],
    copybook: ['copybooks', '.cpy'], data: ['data', '.txt']
};

/** Where extract() puts a resource, relative to manifest.json. */
const placed = (resource: Resource) =>
    `${FOLDERS[resource.kind][0]}/${resource.name}${FOLDERS[resource.kind][1]}`;

/** manifest.json, version 1. Paths are relative; no local paths are written. */
export function manifestDocument(
    graph: JobGraph,
    resources: Resource[],
    origin: string
) {
    const at = (location: string | undefined) => {
        const resource = resources.find((item) => item.location === location);
        return resource && placed(resource);
    };
    const data = (dataset: string) => resources.find((item) =>
        item.kind === 'data' && item.name === dataset);
    const dataset = (name: string, role: 'input' | 'intermediate' | 'output') =>
        ({ name, role, file: data(name) ? placed(data(name)!) : null });
    return {
        schema_version: '1',
        origin,
        extracted_at: new Date().toISOString(),
        dependency_basis: 'inferred from JCL dataset references; no scheduler definitions read',
        jobs: graph.jobs.map((job, index) => ({
            name: job.name,
            order: index + 1,
            jcl: at(job.location),
            steps: job.steps.map((step) => ({
                name: step.name,
                program: step.program ?? null,
                procedure: step.procedure ?? null,
                cond: step.cond ?? null,
                dd: step.dds.map((dd) =>
                    ({ name: dd.name, dataset: dd.dsn ?? null, disp: dd.disp }))
            })),
            programs: job.programs.map((program) => ({
                name: program.name,
                status: program.status,
                source: at(program.location) ?? null,
                copybooks: program.copybooks.map((copybook) =>
                    ({ name: copybook.name, source: at(copybook.location) ?? null }))
            }))
        })),
        links: graph.links,
        datasets: [
            ...graph.inputs.map((name) => dataset(name, 'input')),
            ...[...new Set(graph.links.map((link) => link.dataset))]
                .map((name) => dataset(name, 'intermediate')),
            ...graph.outputs.map((name) => dataset(name, 'output'))
        ],
        unresolved: graph.unresolved
    };
}

/** The {path: text} the workflow contract takes: JCL, programs and copybooks. */
export function snapshot(
    graph: JobGraph,
    resources: Resource[]
): { [file: string]: string } {
    const used = new Set(manifest(graph).map((entry) => entry.location));
    return Object.fromEntries(resources
        .filter((item) => item.kind !== 'data' && used.has(item.location))
        .map((item) => [placed(item), item.text.replace(/\r\n/g, '\n')]));
}

/** Writes the resources the jobs use, with the manifest. Never overwrites. */
export async function extract(
    target: string,
    graph: JobGraph,
    resources: Resource[],
    origin: string
): Promise<number> {
    const used = new Set(manifest(graph).map((entry) => entry.location));
    const files = resources.filter((resource) => used.has(resource.location) ||
        resource.kind === 'data' && graph.inputs.includes(resource.name));
    await mkdir(target); // fails when it exists
    for (const resource of files) {
        const file = path.join(target, placed(resource));
        await mkdir(path.dirname(file), { recursive: true });
        await writeFile(file, resource.text, { flag: 'wx' });
    }
    await writeFile(path.join(target, 'snapshot.json'),
        JSON.stringify(snapshot(graph, resources), null, 2));
    await writeFile(path.join(target, 'manifest.json'),
        JSON.stringify(manifestDocument(graph, resources, origin), null, 2));
    return files.length;
}
