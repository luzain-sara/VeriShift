// Puts jobs, programs, copybooks and datasets together. Nothing is assumed:
// what cannot be found is listed as such. No 'vscode' import.
import { copyTarget } from './copybooks';
import { Job, conditionText, parseJcl } from './jcl';

/** One file that was read: a local path or a mainframe member. */
export interface Resource {
    kind: 'jcl' | 'cobol' | 'copybook' | 'data';
    /** Member or file name without its extension; a dataset name for data. */
    name: string;
    location: string;
    text: string;
}

export interface Program {
    name: string;
    /** 'utility' is supplied by the system; 'missing' was not found. */
    status: 'found' | 'missing' | 'utility';
    location?: string;
    copybooks: { name: string; location?: string }[];
}

export interface GraphJob {
    name: string;
    location: string;
    steps: Job['steps'];
    programs: Program[];
}

/** One job writes a dataset that another reads. */
export interface Link {
    from: string;
    to: string;
    dataset: string;
}

export interface JobGraph {
    /** In an order that respects the links. */
    jobs: GraphJob[];
    links: Link[];
    /** Datasets read but written by no discovered job, and the reverse. */
    inputs: string[];
    outputs: string[];
    unresolved: string[];
}

const UTILITIES = new Set(['IEFBR14', 'IEBGENER', 'IEBCOPY', 'IDCAMS', 'SORT',
    'ICEMAN', 'IKJEFT01', 'IKJEFT1A', 'IKJEFT1B', 'DFSRRC00', 'BPXBATCH', 'FTP']);

export function buildGraph(resources: Resource[]): JobGraph {
    const find = (kind: Resource['kind'], name: string) =>
        resources.find((item) => item.kind === kind && item.name === name);
    const unresolved = new Set<string>();

    const program = (name: string, job: string): Program => {
        const source = find('cobol', name);
        if (!source) {
            if (UTILITIES.has(name)) {
                if (name.startsWith('IKJEFT') || name === 'DFSRRC00') {
                    unresolved.add(`${job}: ${name} runs another program named in its input, which is not read.`);
                }
                return { name, status: 'utility', copybooks: [] };
            }
            unresolved.add(`${job}: no source found for program ${name}.`);
            return { name, status: 'missing', copybooks: [] };
        }
        const copybooks: Program['copybooks'] = [];
        const pending = [source.text];
        while (pending.length) {
            for (const line of pending.pop()!.split('\n')) {
                const wanted = copyTarget(line)?.toUpperCase();
                if (!wanted || copybooks.some((item) => item.name === wanted)) {
                    continue;
                }
                const copybook = find('copybook', wanted);
                copybooks.push({ name: wanted, location: copybook?.location });
                if (copybook) {
                    pending.push(copybook.text);
                } else {
                    unresolved.add(`${name}: copybook ${wanted} was not found.`);
                }
            }
        }
        return { name, status: 'found', location: source.location, copybooks };
    };

    const jobs: GraphJob[] = [];
    const written = new Map<string, Set<string>>();
    const read = new Map<string, Set<string>>();
    for (const resource of resources.filter((item) => item.kind === 'jcl')) {
        const parsed = parseJcl(resource.text);
        for (const job of parsed) {
            const names: string[] = [];
            for (const step of job.steps) {
                const where = `${job.name} step ${step.name}`;
                if (step.procedure) {
                    unresolved.add(`${where}: procedure ${step.procedure} is not expanded.`);
                } else if (step.program!.includes('&')) {
                    unresolved.add(`${where}: the program name is a symbol (${step.program}).`);
                } else {
                    names.push(step.program!);
                }
                for (const { name: dd, dsn, disp } of step.dds) {
                    // Temporary and back-referenced datasets stay in the job.
                    if (!dsn || dsn.startsWith('&&') || dsn.startsWith('*.') ||
                        /^(STEPLIB|JOBLIB|SYSLIB)$/.test(dd)) {
                        continue;
                    }
                    if (dsn.includes('&')) {
                        unresolved.add(`${where}: dataset ${dsn} has a symbol that is not substituted.`);
                        continue;
                    }
                    const dataset = dsn.replace(/\([+-]?\d+\)$/, '');
                    const into = disp === 'NEW' || disp === 'MOD' ? written : read;
                    into.set(dataset, (into.get(dataset) ?? new Set()).add(job.name));
                }
            }
            if (job.cond) {
                unresolved.add(`${job.name}: COND= on the JOB statement is not supported.`);
            }
            for (const step of job.steps) {
                if (step.cond && !conditionText(step.cond)) {
                    unresolved.add(`${job.name} step ${step.name}: COND=${step.cond} is not understood.`);
                }
            }
            if (job.conditional) {
                unresolved.add(`${job.name}: IF/ELSE/ENDIF is not supported; ` +
                    'which steps run is not known.');
            }
            for (const member of job.includes) {
                unresolved.add(`${job.name}: INCLUDE ${member} is not read.`);
            }
            jobs.push({
                name: job.name,
                location: resource.location,
                steps: job.steps,
                programs: [...new Set(names)].map((name) => program(name, job.name))
            });
        }
        if (!parsed.length) {
            unresolved.add(`${resource.location}: no JOB statement, so it is not shown.`);
        }
    }

    const links: Link[] = [];
    const inputs: string[] = [];
    const outputs: string[] = [];
    for (const [dataset, readers] of read) {
        const writers = written.get(dataset);
        if (!writers) {
            inputs.push(dataset);
        }
        if (writers && writers.size > 1) {
            unresolved.add(`${dataset} is written by several jobs: ` +
                `${[...writers].join(', ')}.`);
        }
        for (const from of writers ?? []) {
            for (const to of readers) {
                if (from !== to) {
                    links.push({ from, to, dataset });
                }
            }
        }
    }
    for (const dataset of written.keys()) {
        if (!read.has(dataset)) {
            outputs.push(dataset);
        }
    }

    // Writers before readers; a circle has no order, so say so.
    const waiting = [...jobs].sort((a, b) => a.name.localeCompare(b.name));
    const ordered: GraphJob[] = [];
    while (waiting.length) {
        let next = waiting.findIndex((job) => !links.some((link) =>
            link.to === job.name && waiting.some((other) => other.name === link.from)));
        if (next < 0) {
            unresolved.add('Some jobs depend on each other in a circle; their order is unknown.');
            next = 0;
        }
        const ready = waiting.filter((job) => !links.some((link) =>
            link.to === job.name && waiting.some((other) => other.name === link.from)));
        if (ready.length > 1) {
            unresolved.add('The datasets do not say which runs first: ' +
                `${ready.map((job) => job.name).join(' or ')}.`);
        }
        ordered.push(...waiting.splice(next, 1));
    }
    return { jobs: ordered, links, inputs, outputs, unresolved: [...unresolved] };
}

export interface ManifestEntry {
    resource: string;
    type: 'JCL' | 'COBOL' | 'Copybook' | 'Dataset';
    status: 'Extracted' | 'Missing' | 'System utility' | 'External input' | 'Produced by the jobs';
    location?: string;
}

export function manifest(graph: JobGraph): ManifestEntry[] {
    const rows = new Map<string, ManifestEntry>();
    const add = (entry: ManifestEntry) => rows.set(`${entry.type} ${entry.resource}`, entry);
    for (const job of graph.jobs) {
        add({ resource: job.name, type: 'JCL', status: 'Extracted', location: job.location });
        for (const program of job.programs) {
            add({
                resource: program.name,
                type: 'COBOL',
                status: program.status === 'found' ? 'Extracted'
                    : program.status === 'utility' ? 'System utility' : 'Missing',
                location: program.location
            });
            for (const copybook of program.copybooks) {
                add({
                    resource: copybook.name,
                    type: 'Copybook',
                    status: copybook.location ? 'Extracted' : 'Missing',
                    location: copybook.location
                });
            }
        }
    }
    for (const dataset of graph.inputs) {
        add({ resource: dataset, type: 'Dataset', status: 'External input' });
    }
    for (const dataset of [...graph.links.map((link) => link.dataset), ...graph.outputs]) {
        add({ resource: dataset, type: 'Dataset', status: 'Produced by the jobs' });
    }
    return [...rows.values()];
}
