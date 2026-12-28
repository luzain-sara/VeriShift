import * as vscode from 'vscode';
import { ApiError } from '../api/request';
import { Deployment, Job } from '../models/deployment';
import { candidateSha } from '../services/candidate';
import {
    deploymentStatus,
    environmentLabel,
    isRunning
} from '../services/deploymentReport';
import { MainframeViews } from '../views/MainframeProvider';
import { CommandContext } from './context';

const POLL_INTERVAL_MS = 3000;

/**
 * Everything that writes to the mainframe asks first. The backend decides what
 * may be deployed; this only shows it and passes on the user's decision.
 */
export function registerDeployment(
    context: CommandContext,
    mainframe: MainframeViews,
    wait = () => new Promise<void>(
        (done) => setTimeout(done, POLL_INTERVAL_MS))
): vscode.Disposable[] {
    const api = context.api.deployments;

    const confirm = async (title: string, detail: string, button: string) =>
        await vscode.window.showWarningMessage(
            title, { modal: true, detail }, button) === button;

    /** Shows why the backend refused, in full. */
    const explainRefusal = async (error: unknown) => {
        if (!(error instanceof ApiError) || error.status !== 409) {
            throw error;
        }
        await vscode.window.showErrorMessage('Not deployed.',
            { modal: true, detail: error.message.replace(/; /g, ';\n') });
    };

    const progress = <T>(title: string, task: () => Promise<T>) =>
        vscode.window.withProgress(
            { location: vscode.ProgressLocation.Notification, title }, task);

    const refreshHistory = () =>
        vscode.commands.executeCommand('verishift.refreshHistory');

    /** The second action: the upload itself. */
    const approve = async (planned: Deployment) => {
        const { uss_root } = await api.capabilities();
        const confirmed = await confirm(
            `Upload run ${planned.run_id} to ${planned.host}?`,
            [
                `Deployment ${planned.id}, requested by ${planned.requested_by}`,
                `Environment: ${environmentLabel(planned.environment)}`,
                'Contents: candidate.py (the approved Python)',
                `Candidate sha256: ${planned.candidate_sha256}`,
                `Destination: a new folder under ${uss_root ?? '(unknown)'}. ` +
                'The backend names it; existing files are not overwritten.'
            ].join('\n'),
            'Upload');
        if (!confirmed) {
            vscode.window.showInformationMessage(
                `Nothing was uploaded. Deployment ${planned.id} stays planned.`);
            return;
        }
        const approver = await context.askReviewer();
        if (approver === undefined) {
            return;
        }
        let done: Deployment;
        try {
            done = await progress('Uploading and checking the file', () =>
                api.approve(planned.id, planned.candidate_sha256, approver));
        } catch (error) {
            return explainRefusal(error);
        } finally {
            // Even a failed upload changes what the history should say.
            await refreshHistory();
        }
        await showIntegrity(done);
    };

    const showIntegrity = async (deployment: Deployment) => {
        await context.documents.openDeployment(deployment.id);
        if (deployment.status === 'deployed') {
            vscode.window.showInformationMessage(
                `Deployment ${deployment.id}: the file in ` +
                `${deployment.directory} matches the approved candidate.`);
        } else {
            vscode.window.showErrorMessage(
                `Deployment ${deployment.id} FAILED the integrity check: ` +
                'the file on the mainframe is not the approved candidate.');
        }
    };

    /** Shows progress until the job ends, then opens its output. */
    const follow = async (job: Job) => {
        mainframe.changedJobs();
        const last = await vscode.window.withProgress(
            {
                location: vscode.ProgressLocation.Notification,
                title: `Job ${job.id} (${job.jobname ?? 'submitting'})`,
                cancellable: true
            },
            async (report, token) => {
                let current = job;
                while (isRunning(current) && !token.isCancellationRequested) {
                    report.report({ message: current.status });
                    await wait();
                    current = await api.refreshJob(current.id);
                }
                return current;
            });
        mainframe.changedJobs();
        await context.documents.openJob(last.id);
    };

    const deploy = context.register('verishift.deploy', async (item) => {
        const capabilities = await api.capabilities();
        if (!capabilities.deploy) {
            throw new Error('Deployment is not available: ' +
                (capabilities.problem ??
                    'no USS folder is configured on the Zowe adapter.'));
        }
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        const run = await context.api.getRun(id);
        const sha = candidateSha(run.python_source);
        if (!sha) {
            throw new Error(`Run ${id} has no Python candidate yet.`);
        }
        const planned = await confirm(
            `Plan a deployment of "${run.name}" (run ${id})?`,
            'This only records a plan. Nothing is sent to the mainframe ' +
            'until you confirm the upload in the next step.',
            'Plan');
        if (!planned) {
            return;
        }
        const person = await context.askReviewer();
        if (person === undefined) {
            return;
        }
        let deployment: Deployment;
        try {
            deployment = await api.plan(id, sha, person);
        } catch (error) {
            return explainRefusal(error);
        }
        await refreshHistory();
        await approve(deployment);
    });

    const runCase = async (deployment: Deployment) => {
        const run = await context.api.getRun(deployment.run_id);
        const testCaseId = await vscode.window.showQuickPick(
            (run.test_cases ?? []).map((testCase) => testCase.id),
            { title: 'Which test case?', ignoreFocusOut: true });
        if (!testCaseId || !await confirm(
            `Run ${testCaseId} on ${deployment.host}?`,
            `A job runs ${deployment.directory}/candidate.py. Its output is ` +
            'compared with the COBOL results from the sandbox.\n' +
            `Environment: ${environmentLabel(deployment.environment)}`,
            'Submit job')) {
            return;
        }
        const person = await context.askReviewer();
        if (person === undefined) {
            return;
        }
        await follow(await progress('Submitting the job',
            () => api.execute(deployment.id, testCaseId, person)));
    };

    const history = context.register('verishift.deployments', async (item) => {
        const capabilities = await api.capabilities();
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        const deployments = await api.forRun(id);
        if (deployments.length === 0) {
            vscode.window.showInformationMessage(
                `Run ${id} has no deployments yet.`);
            return;
        }
        const chosen = await vscode.window.showQuickPick(
            [...deployments].reverse().map((deployment) => ({
                label: `Deployment ${deployment.id}`,
                description: deploymentStatus(deployment),
                detail: `${deployment.created_at}, requested by ` +
                    deployment.requested_by,
                deployment
            })),
            { title: `Deployments of run ${id}`, ignoreFocusOut: true });
        if (!chosen) {
            return;
        }
        const { deployment } = chosen;
        const onMainframe = deployment.status === 'deployed' ||
            deployment.status === 'integrity_failed';

        const actions = ['Show details'];
        if (deployment.status === 'planned' && deployment.current) {
            actions.push('Upload...');
        }
        if (onMainframe) {
            actions.push('Check the file again');
        }
        if (deployment.status === 'deployed' && deployment.current &&
            capabilities.run_python) {
            actions.push('Run a test case...');
        }
        const action = actions.length === 1 ? actions[0]
            : await vscode.window.showQuickPick(actions,
                { title: `Deployment ${deployment.id}`, ignoreFocusOut: true });

        if (action === 'Show details') {
            await context.documents.openDeployment(deployment.id);
        } else if (action === 'Upload...') {
            await approve(deployment);
        } else if (action === 'Check the file again') {
            await showIntegrity(await progress('Reading the file back',
                () => api.verify(deployment.id)));
            await refreshHistory();
        } else if (action === 'Run a test case...') {
            await runCase(deployment);
        }
    });

    const submitJcl = context.register('verishift.submitJcl', async () => {
        const capabilities = await api.capabilities();
        if (capabilities.jcl_members.length === 0) {
            throw new Error(capabilities.problem ??
                'No JCL member is on the adapter\'s allowlist.');
        }
        const member = await vscode.window.showQuickPick(
            capabilities.jcl_members,
            { title: 'Submit which JCL member?', ignoreFocusOut: true });
        if (!member || !await confirm(
            `Submit ${member}?`,
            'The job does whatever this member says on the mainframe.\n' +
            `Environment: ${environmentLabel(capabilities.environment)}`,
            'Submit job')) {
            return;
        }
        const person = await context.askReviewer();
        if (person === undefined) {
            return;
        }
        await follow(await progress('Submitting the job',
            () => api.submitMember(member, person)));
    });

    const showJob = context.register('verishift.showJob', async (id) => {
        const job = await api.job(id);
        if (isRunning(job)) {
            await follow(job);
        } else {
            await context.documents.openJob(job.id);
        }
    });

    const openSpool = context.register(
        'verishift.openSpool', (jobId: number, index: number) =>
            context.documents.openSpool(jobId, index));

    return [deploy, history, submitJcl, showJob, openSpool];
}
