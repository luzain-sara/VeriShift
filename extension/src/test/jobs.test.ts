// The application is the SAMPLE in samples/bank-batch; the mainframe is MOCKED.
import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import * as path from 'node:path';
import { test } from 'node:test';
import { extract, fromFolder, fromMainframe, snapshot } from '../services/discovery';
import { parseJcl } from '../services/jcl';
import { Resource, buildGraph, manifest } from '../services/jobGraph';
import { jobGraphHtml } from '../views/jobGraphPage';

const sample = () => fromFolder(path.join(__dirname, '../../samples/bank-batch'));

const jcl = (text: string): Resource =>
    ({ kind: 'jcl', name: 'J', location: 'J.jcl', text });

test('steps, continued DD statements and in-stream data are read', () => {
    const [job] = parseJcl([
        "//NIGHTLY  JOB (A),'X Y',CLASS=A",
        '//* //NOTME EXEC PGM=NOPE',
        '//S1 EXEC PGM=ALPHA,PARM=X',
        '//IN   DD DSN=A.B.IN,',
        '//        DISP=SHR',
        '//     DD DSN=A.B.MORE,DISP=SHR',
        '//SYSIN DD DATA',
        '//FAKE EXEC PGM=NOPE',
        '/*',
        '//OUT  DD DSN=A.B.OUT,DISP=(NEW,CATLG)',
        '//S2 EXEC MYPROC'
    ].join('\n'));

    assert.equal(job.name, 'NIGHTLY');
    assert.deepEqual(job.steps.map((step) => step.program ?? step.procedure),
        ['ALPHA', 'MYPROC']);
    assert.deepEqual(job.steps[0].dds.map((dd) => [dd.name, dd.dsn, dd.disp]), [
        ['IN', 'A.B.IN', 'SHR'], ['IN', 'A.B.MORE', 'SHR'],
        ['SYSIN', undefined, 'NEW'], ['OUT', 'A.B.OUT', 'NEW']
    ]);
});

test('the sample is three jobs in the order of their datasets', () => {
    const graph = buildGraph(sample());

    assert.deepEqual(graph.jobs.map((job) => job.name),
        ['DLYEXTR', 'DLYINT', 'DLYRPT']);
    assert.deepEqual(graph.links.map((l) => [l.from, l.to, l.dataset]), [
        ['DLYEXTR', 'DLYINT', 'DEMO.BANK.ACTIVE'],
        ['DLYINT', 'DLYRPT', 'DEMO.BANK.POSTED']
    ]);
    assert.deepEqual(graph.inputs, ['DEMO.BANK.CUSTOMER']);
    assert.deepEqual(graph.jobs[1].programs[0].copybooks.map((c) => c.name),
        ['ACCTREC', 'RATES']);
    assert.deepEqual(graph.unresolved, []);
});

test('what cannot be found is reported, never invented', () => {
    const graph = buildGraph([jcl([
        '//ONE JOB', '//A EXEC PGM=GONE', '//B EXEC PROC=LOAD',
        '//D DD DSN=&HLQ..DATA,DISP=SHR', '//TWO JOB', '//S EXEC PGM=IEFBR14'
    ].join('\n'))]);

    assert.equal(graph.links.length, 0); // two jobs are not a sequence
    assert.match(graph.unresolved.join('\n'), /GONE/);
    assert.match(graph.unresolved.join('\n'), /LOAD is not expanded/);
    assert.match(graph.unresolved.join('\n'), /&HLQ/);
    const status = Object.fromEntries(
        manifest(graph).map((entry) => [entry.resource, entry.status]));
    assert.equal(status.GONE, 'Missing');
    assert.equal(status.IEFBR14, 'System utility');
});

test('jobs that need each other are not given a made up order', () => {
    const graph = buildGraph([jcl([
        '//ONE JOB', '//S EXEC PGM=SORT',
        '//I DD DSN=B,DISP=SHR', '//O DD DSN=A,DISP=(NEW,CATLG)',
        '//TWO JOB', '//S EXEC PGM=SORT',
        '//I DD DSN=A,DISP=SHR', '//O DD DSN=B,DISP=(NEW,CATLG)'
    ].join('\n'))]);

    assert.equal(graph.jobs.length, 2);
    assert.match(graph.unresolved.join(), /circle/);
});

test('extraction writes what the jobs use and the manifest', async () => {
    const target = path.join(mkdtempSync(path.join(tmpdir(), 'verishift-')), 'out');
    const resources = sample();

    const count = await extract(target, buildGraph(resources), resources, 'test');

    assert.equal(count, 9); // 3 JCL, 3 programs, 2 copybooks, 1 input
    assert.ok(existsSync(path.join(target, 'copybooks', 'RATES.cpy')));
    const saved = JSON.parse(readFileSync(path.join(target, 'manifest.json'), 'utf8'));
    assert.equal(saved.links.length, 2);
    assert.deepEqual(saved.jobs.map((j: any) => [j.name, j.order, j.jcl]), [
        ['DLYEXTR', 1, 'jcl/DLYEXTR.jcl'], ['DLYINT', 2, 'jcl/DLYINT.jcl'],
        ['DLYRPT', 3, 'jcl/DLYRPT.jcl']
    ]);
    assert.equal(saved.jobs[0].steps[0].dd[0].name, 'CUSTIN');
    assert.equal(saved.datasets[0].file, 'data/DEMO.BANK.CUSTOMER.txt');
    assert.ok(!JSON.stringify(saved).includes(__dirname.slice(0, 8)));
    await assert.rejects(extract(target, buildGraph(resources), resources, 'test'));
});

test('the mainframe is read by dataset type and failures are kept', async () => {
    const texts: Record<string, string> = {
        'X.JCL(J1)': '//J1 JOB\n//S EXEC PGM=P1', 'X.CBL(P1)': '       COPY C1.'
    };
    const { resources, warnings } = await fromMainframe({
        datasets: async () => ({ names: ['X.JCL', 'X.CBL', 'X.CPY', 'X.DATA'], truncated: false }),
        members: async (dataset) => {
            assert.notEqual(dataset, 'X.DATA');
            return {
                names: { 'X.JCL': ['J1'], 'X.CBL': ['P1'], 'X.CPY': ['C1'] }[dataset]!,
                truncated: false
            };
        },
        member: async (dataset, member) => {
            const text = texts[`${dataset}(${member})`];
            if (!text) {
                throw new Error('not authorized');
            }
            return text;
        }
    });

    assert.equal(resources.length, 2);
    assert.match(warnings.join(), /X\.CPY\(C1\): not authorized/);
    assert.match(buildGraph(resources).unresolved.join(), /C1 was not found/);
});

test('the page escapes names and says how the order was found', () => {
    const graph = buildGraph(sample());
    graph.unresolved.push('<script>bad</script>');

    const html = jobGraphHtml(graph, 'a sample folder', 'n');

    assert.doesNotMatch(html, /<script>bad/);
    assert.match(html, /inferred from JCL/);
});

test('an order the datasets do not decide is said to be unknown', () => {
    const graph = buildGraph([jcl(
        ['//ONE JOB', '//S EXEC PGM=SORT', '//TWO JOB', '//S EXEC PGM=SORT'].join('\n'))]);

    assert.match(graph.unresolved.join(), /which runs first: ONE or TWO/);
});

test('a conditional step says so, and the snapshot holds only sources', () => {
    const resources = fromFolder(path.join(__dirname, '../../samples/conditional-batch'));
    const graph = buildGraph(resources);

    assert.equal(graph.jobs[0].steps[1].cond, '(4,LT,VALIDATE)');
    assert.match(jobGraphHtml(graph, 'sample', 'n'),
        /COND=\(4,LT,VALIDATE\): skipped when 4 is less than the return code of VALIDATE/);
    assert.deepEqual(Object.keys(snapshot(graph, resources)).sort(), [
        'cobol/TXNTOT.cbl', 'cobol/TXNVAL.cbl', 'copybooks/TXNREC.cpy', 'jcl/VALJOB.jcl'
    ]);
});

test('IF statements are reported as not read', () => {
    const graph = buildGraph([jcl(
        ['//ONE JOB', '//S EXEC PGM=SORT', '// IF (S.RC > 4) THEN', '// ENDIF'].join('\n'))]);

    assert.match(graph.unresolved.join(), /IF\/ELSE\/ENDIF/);
});

test('IF, in-stream data and odd COND are shown, never dropped', () => {
    const graph = buildGraph([jcl([
        '//ONE JOB', '//A EXEC PGM=SORT', '//SYSIN DD *', 'X', 'Y', '/*',
        '// IF (A.RC > 4) THEN', '//B EXEC PGM=SORT,COND=((8,LT),EVEN)',
        '// ELSE', '//C EXEC PGM=SORT,COND=(BAD)', '// ENDIF'
    ].join('\n'))]);
    const html = jobGraphHtml(graph, 'x', 'n');

    assert.match(html, /reads 2 lines of in-stream data on DD SYSIN/);
    assert.match(html, /inside IF \(A\.RC &#62; 4\)/);
    assert.match(html, /inside ELSE of IF/);
    assert.match(html, /8 is less than the return code of any earlier step; or runs even/);
    assert.match(graph.unresolved.join(), /IF\/ELSE\/ENDIF is not supported/);
    assert.match(graph.unresolved.join(), /COND=\(BAD\) is not understood/);
});
