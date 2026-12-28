// All data here is MOCK DATA in the shape of the deployment routes.
import { commandFor, script, sent } from './fakeVscode'; // must stay first
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DeploymentsApi } from '../api/deployments';
import { ApiError } from '../api/request';
import { registerDeployment } from '../commands/deployment';
import { CommandContext } from '../commands/context';
import { Deployment, Job } from '../models/deployment';
import { deploymentStatus, jobText } from '../services/deploymentReport';

const planned = {
    id: 5, run_id: 1, status: 'planned', candidate_sha256: 'abc',
    host: 'mock.invalid', directory: null, files: [], integrity: null,
    requested_by: 'Mock', approved_by: null, error_code: null,
    created_at: 'now', current: true
} as unknown as Deployment;

const job = {
    id: 3, kind: 'python', deployment_id: 5, test_case_id: 'T1',
    member: null, jobname: 'VS00003', jobid: 'JOB00001', status: 'finished',
    retcode: 'CC 0000', requested_by: 'Mock', error_code: null,
    created_at: 'now',
    spool: [{ stepname: 'RUN', ddname: 'SYSOUT', content: 'MOCK', truncated: true }],
    parity: { verdict: 'mismatch', channels: ['stdout'], diffs: [
        { channel: 'stdout', line: 1, expected: '10.00', actual: '1.00' }] }
} as Job;

function setUp(answers: Record<string, unknown>) {
    const deployments = new DeploymentsApi(async (path, body) => {
        sent.push({ path, body });
        const answer = answers[path];
        if (answer instanceof Error || answer === undefined) {
            throw answer ?? new ApiError('http', 'Not Found', 404);
        }
        return answer;
    });
    const opened: string[] = [];
    const context = new CommandContext(
        { deployments, getRun: async () => ({
            name: 'MOCK', python_source: 'x', test_cases: [{ id: 'T1' }] }) } as any,
        {} as any,
        {
            openDeployment: async (id: number) => { opened.push(`d${id}`); },
            openJob: async (id: number) => { opened.push(`j${id}`); }
        } as any,
        { get: () => 'Mock', update: async () => {} } as any);
    context.pickRunId = async () => 1;
    context.askReviewer = async () => 'Mock';
    registerDeployment(context, { changedJobs() {} } as any, async () => {});
    return opened;
}

const capabilities = {
    deploy: true, run_python: true, uss_root: '/u/mock',
    jcl_members: ['MOCK.JCL(A)'], problem: null
};
const answers = {
    '/api/mainframe/capabilities': capabilities,
    '/api/runs/1/deployments': planned,
    '/api/deployments/5/approve':
        { ...planned, status: 'deployed', directory: '/u/mock/d5' }
};
const posts = () => sent.filter((s) => s.body !== undefined).map((s) => s.path);

test('dismissing the upload confirmation uploads nothing', async () => {
    const opened = setUp(answers);
    script(['Plan', undefined]);
    await commandFor('verishift.deploy')();

    assert.deepEqual(posts(), ['/api/runs/1/deployments']);
    assert.deepEqual(opened, []);
});

test('two confirmations plan, then upload the named candidate', async () => {
    const opened = setUp(answers);
    const messages = script(['Plan', 'Upload']);
    await commandFor('verishift.deploy')();

    assert.deepEqual(posts(),
        ['/api/runs/1/deployments', '/api/deployments/5/approve']);
    assert.deepEqual(sent.at(-1)?.body, {
        approver: 'Mock', expected_candidate_sha256: 'abc', confirm: true });
    assert.deepEqual(opened, ['d5']);
    assert.match(messages.join('\n'), /matches the approved candidate/);
});

test('a refusal is shown with its reasons and nothing is uploaded', async () => {
    setUp({ ...answers, '/api/runs/1/deployments':
        new ApiError('http', 'MOCK: no approval; mock evidence', 409) });
    const messages = script(['Plan']);
    await commandFor('verishift.deploy')();

    assert.equal(posts().length, 1);
    assert.match(messages.join('\n'), /no approval;\nmock evidence/);
});

test('a JCL member is submitted only after confirming, then followed', async () => {
    const running = { ...job, status: 'submitted', parity: null };
    const opened = setUp({
        ...answers,
        '/api/mainframe/jobs': running,
        '/api/mainframe/jobs/3/refresh': job
    });
    script([undefined], ['MOCK.JCL(A)']);
    await commandFor('verishift.submitJcl')();
    assert.deepEqual(posts(), []);

    script(['Submit job'], ['MOCK.JCL(A)']);
    await commandFor('verishift.submitJcl')();
    assert.deepEqual(posts(),
        ['/api/mainframe/jobs', '/api/mainframe/jobs/3/refresh']);
    assert.deepEqual(opened, ['j3']);
});

test('a backend without deployment routes says so', async () => {
    setUp({});
    const messages = script([]);
    await commandFor('verishift.deploy')();
    assert.match(messages.join('\n'), /no deployment support/);
});

test('failed and out-of-date results are not shown as success', () => {
    assert.equal(deploymentStatus({ ...planned,
        status: 'integrity_failed', current: false }),
        'FAILED integrity check, out of date');
    const text = jobText(job);
    assert.match(text, /results: MISMATCH/);
    assert.match(text, /expected "10.00", got "1.00"/);
    assert.match(text, /cut off by the backend/);
    assert.match(jobText({ ...job, environment: 'stand-in' }),
        /stand-in \(NOT a real mainframe\)/);
});

test('a deployment refreshes the Deployment History view', async () => {
    const vscode = require('vscode');
    const ran: string[] = [];
    const before = vscode.commands.executeCommand;
    vscode.commands.executeCommand = async (name: string) => { ran.push(name); };
    setUp(answers);
    script(['Plan', 'Upload']);
    await commandFor('verishift.deploy')();
    vscode.commands.executeCommand = before;

    assert.ok(ran.includes('verishift.refreshHistory'));
});
