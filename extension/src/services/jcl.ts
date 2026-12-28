// Reads what a JCL member says about its steps and datasets. No 'vscode' import.
// Procedures are not expanded and symbols are not substituted: both are
// reported as unresolved rather than guessed.

export interface Dd {
    name: string;
    dsn?: string;
    /** NEW, OLD, SHR or MOD; NEW is what JCL assumes. */
    disp: string;
    /** Lines of in-stream data after DD * or DD DATA. */
    inline?: number;
}

export interface Step {
    name: string;
    program?: string;
    procedure?: string;
    /** COND= as written: it says when the step is SKIPPED. */
    cond?: string;
    /** The IF branches around the step, as written. */
    when?: string[];
    dds: Dd[];
}

export interface Job {
    name: string;
    steps: Step[];
    /** INCLUDE members, which are not read. */
    includes: string[];
    /** IF statements, which are shown but not evaluated. */
    conditional?: boolean;
    /** COND= on the JOB statement. */
    cond?: string;
}

interface Statement {
    name: string;
    operation: string;
    operands: string;
    inline?: number;
}

/** Joins continued lines and drops comments and in-stream data. */
function statements(text: string): Statement[] {
    const found: Statement[] = [];
    let open: Statement | undefined;
    let delimiter: string | undefined;
    let holdsJcl = false;
    let data: Statement | undefined;
    for (const raw of text.split(/\r?\n/)) {
        const line = raw.slice(0, 72).trimEnd();
        if (delimiter !== undefined) {
            if (line.startsWith(delimiter)) {
                delimiter = undefined;
                continue;
            }
            // After DD * a new statement also ends the data.
            if (holdsJcl || !line.startsWith('//')) {
                data!.inline = (data!.inline ?? 0) + 1;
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
                operands: match[2].toUpperCase() === 'IF'
                    ? match[3].trim() : operandsOf(match[3])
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
            data = open;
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

/** The value of KEY=, keeping a parenthesised or quoted value together. */
function parameter(operands: string, key: string): string | undefined {
    const start = new RegExp(`(?:^|,)${key}=`, 'i').exec(operands);
    if (!start) {
        return undefined;
    }
    let depth = 0;
    let quoted = false;
    let value = '';
    for (const character of operands.slice(start.index + start[0].length)) {
        if (character === "'") {
            quoted = !quoted;
        } else if (!quoted) {
            depth += character === '(' ? 1 : character === ')' ? -1 : 0;
            if (character === ',' && depth === 0) {
                break;
            }
        }
        value += character;
    }
    return value.replace(/^'|'$/g, '');
}

const COMPARE: { [operator: string]: string } = {
    EQ: 'equal to', NE: 'not equal to', GT: 'greater than',
    GE: 'at least', LT: 'less than', LE: 'at most'
};

/**
 * COND= in words, or undefined when it is not one of the forms understood.
 * It says when a step is skipped: COND=(4,LT,S) skips when 4 < RC of S.
 */
export function conditionText(cond: string): string | undefined {
    const parts = cond.match(/\([^()]*\)|[^(),]+/g);
    const said = parts?.map((part) => {
        if (part === 'EVEN' || part === 'ONLY') {
            return part === 'EVEN'
                ? 'runs even after an earlier step abends'
                : 'runs only after an earlier step abends';
        }
        const test = /^\(?(\d+),(EQ|NE|GT|GE|LT|LE)(?:,([A-Z0-9#@$.]+))?\)?$/
            .exec(part.startsWith('(') ? part : `(${cond.replace(/^\(|\)$/g, '')})`);
        return test && `skipped when ${test[1]} is ${COMPARE[test[2]]} ` +
            `the return code of ${test[3] ?? 'any earlier step'}`;
    });
    // A single test is written without the outer brackets of a list.
    const whole = /^\((\d+),(EQ|NE|GT|GE|LT|LE)(?:,[A-Z0-9#@$.]+)?\)$/.test(cond);
    if (whole) {
        const [, code, op, step] = /^\((\d+),(\w\w)(?:,(.+))?\)$/.exec(cond)!;
        return `skipped when ${code} is ${COMPARE[op]} the return code of ` +
            (step ?? 'any earlier step');
    }
    return said?.length && said.every(Boolean) ? said.join('; or ') : undefined;
}

/** The jobs in one member; usually one. */
export function parseJcl(text: string): Job[] {
    const jobs: Job[] = [];
    let job: Job | undefined;
    let step: Step | undefined;
    let dd = '';
    let branches: string[] = [];
    for (const { name, operation, operands, inline } of statements(text)) {
        if (operation === 'JOB') {
            const jobCond = parameter(operands, 'COND');
            job = { name, steps: [], includes: [], ...(jobCond ? { cond: jobCond } : {}) };
            branches = [];
            jobs.push(job);
            step = undefined;
        } else if (!job) {
            continue;
        } else if (operation === 'EXEC') {
            const program = parameter(operands, 'PGM');
            const first = operands.split(',')[0];
            const cond = parameter(operands, 'COND');
            step = {
                name,
                dds: [],
                ...(cond ? { cond: cond.toUpperCase() } : {}),
                ...(branches.length ? { when: [...branches] } : {}),
                ...program
                    ? { program: program.toUpperCase() }
                    : { procedure: (parameter(operands, 'PROC') ?? first).toUpperCase() }
            };
            dd = '';
            job.steps.push(step);
        } else if (operation === 'IF') {
            job.conditional = true;
            branches.push(`IF ${operands.replace(/\s+THEN\b.*$/i, '')}`);
        } else if (operation === 'ELSE') {
            branches.push(`ELSE of ${branches.pop() ?? 'IF'}`);
        } else if (operation === 'ENDIF') {
            branches.pop();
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
                disp: disp || 'NEW',
                ...(/^(\*|DATA)(,|$)/i.test(operands) ? { inline: inline ?? 0 } : {})
            });
        }
    }
    return jobs;
}
