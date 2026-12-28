// Reads what a JCL member says about its steps and datasets. No 'vscode' import.
// Procedures are not expanded and symbols are not substituted: both are
// reported as unresolved rather than guessed.

export interface Dd {
    name: string;
    dsn?: string;
    /** NEW, OLD, SHR or MOD; NEW is what JCL assumes. */
    disp: string;
}

export interface Step {
    name: string;
    program?: string;
    procedure?: string;
    dds: Dd[];
}

export interface Job {
    name: string;
    steps: Step[];
    /** INCLUDE members, which are not read. */
    includes: string[];
}

interface Statement {
    name: string;
    operation: string;
    operands: string;
}

/** Joins continued lines and drops comments and in-stream data. */
function statements(text: string): Statement[] {
    const found: Statement[] = [];
    let open: Statement | undefined;
    let delimiter: string | undefined;
    let holdsJcl = false;
    for (const raw of text.split(/\r?\n/)) {
        const line = raw.slice(0, 72).trimEnd();
        if (delimiter !== undefined) {
            if (line.startsWith(delimiter)) {
                delimiter = undefined;
                continue;
            }
            // After DD * a new statement also ends the data.
            if (holdsJcl || !line.startsWith('//')) {
                continue;
            }
            delimiter = undefined;
        }
        if (!line.startsWith('//') || line.startsWith('//*')) {
            continue;
        }
        if (open) {
            open.operands += operandsOf(line.slice(2).trimStart());
        } else {
            const match = /^\/\/(\S*)\s+(\S+)\s*(.*)$/.exec(line);
            if (!match) {
                continue;
            }
            open = {
                name: match[1].toUpperCase(),
                operation: match[2].toUpperCase(),
                operands: operandsOf(match[3])
            };
        }
        if (open.operands.endsWith(',')) {
            continue;
        }
        found.push(open);
        if (open.operation === 'DD' && /^(\*|DATA)(,|$)/i.test(open.operands)) {
            const chosen = /DLM=['"]?([^,'"]{2})/i.exec(open.operands)?.[1];
            delimiter = chosen ?? '/*';
            holdsJcl = !!chosen || /^DATA/i.test(open.operands);
        }
        open = undefined;
    }
    return found;
}

/** The operand field: it ends at the first space outside quotes. */
function operandsOf(text: string): string {
    let quoted = false;
    for (let i = 0; i < text.length; i++) {
        if (text[i] === "'") {
            quoted = !quoted;
        } else if (text[i] === ' ' && !quoted) {
            return text.slice(0, i);
        }
    }
    return text;
}

/** The value of KEY=, keeping a parenthesised list together. */
function parameter(operands: string, key: string): string | undefined {
    const match = new RegExp(`(?:^|,)${key}=('[^']*'|\\([^)]*\\)|(?:[^,(]|\\([^)]*\\))*)`, 'i')
        .exec(operands);
    return match?.[1].replace(/^'|'$/g, '');
}

/** The jobs in one member; usually one. */
export function parseJcl(text: string): Job[] {
    const jobs: Job[] = [];
    let job: Job | undefined;
    let step: Step | undefined;
    let dd = '';
    for (const { name, operation, operands } of statements(text)) {
        if (operation === 'JOB') {
            job = { name, steps: [], includes: [] };
            jobs.push(job);
            step = undefined;
        } else if (!job) {
            continue;
        } else if (operation === 'EXEC') {
            const program = parameter(operands, 'PGM');
            const first = operands.split(',')[0];
            step = {
                name,
                dds: [],
                ...program
                    ? { program: program.toUpperCase() }
                    : { procedure: (parameter(operands, 'PROC') ?? first).toUpperCase() }
            };
            dd = '';
            job.steps.push(step);
        } else if (operation === 'INCLUDE') {
            const member = parameter(operands, 'MEMBER');
            if (member) {
                job.includes.push(member.toUpperCase());
            }
        } else if (operation === 'DD' && step) {
            dd = name || dd; // an unnamed DD continues a concatenation
            const disp = (parameter(operands, 'DISP') ?? 'NEW')
                .replace(/^\(/, '').split(/[,)]/)[0].toUpperCase();
            step.dds.push({
                name: dd,
                dsn: (parameter(operands, 'DSN') ?? parameter(operands, 'DSNAME'))
                    ?.toUpperCase(),
                disp: disp || 'NEW'
            });
        }
    }
    return jobs;
}
