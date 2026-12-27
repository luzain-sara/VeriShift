// Plain-text pages for a deployment and a job. No 'vscode' import. Plain text,
// so that nothing from the mainframe is ever rendered as markup.
import { Deployment, Job } from '../models/deployment';

export function isRunning(job: Job): boolean {
    return job.status === 'submitted' || job.status === 'active';
}

export function deploymentStatus(deployment: Deployment): string {
    const status = deployment.status === 'integrity_failed'
        ? 'FAILED integrity check'
        : deployment.status;
    return deployment.current ? status : `${status}, out of date`;
}

export function deploymentText(deployment: Deployment): string {
    const lines = [
        `Deployment ${deployment.id} of run ${deployment.run_id}`,
        '',
        `Status:        ${deploymentStatus(deployment)}`,
        `Mainframe:     ${deployment.host}`,
        `USS folder:    ${deployment.directory ?? '(not created yet)'}`,
        `Candidate:     sha256 ${deployment.candidate_sha256}`,
        `Requested by:  ${deployment.requested_by}`,
        `Approved by:   ${deployment.approved_by ?? '(not approved)'}`,
        `Created:       ${deployment.created_at}`,
        `Checksum:      ${deployment.integrity
            ? `${deployment.integrity.result} (${deployment.integrity.checked_at})`
            : '(not checked)'}`
    ];
    if (deployment.error_code) {
        lines.push(`Error:         ${deployment.error_code}`);
    }
    if (deployment.files.length) {
        lines.push('', 'Files:', ...deployment.files.map((file) =>
            `  ${file.name}  ${file.size} bytes  sha256 ${file.sha256}`));
    }
    if (!deployment.current) {
        lines.push('', 'The run has changed since. Deploy again to run it.');
    }
    return lines.join('\n') + '\n';
}

export function jobText(job: Job): string {
    const what = job.kind === 'python'
        ? `test case ${job.test_case_id} of deployment ${job.deployment_id}`
        : `JCL member ${job.member}`;
    const lines = [
        `Job ${job.id}: ${what}`,
        '',
        `Status:        ${job.status}`,
        `z/OS job:      ${job.jobname ?? '?'} ${job.jobid ?? ''}`.trimEnd(),
        `Return code:   ${job.retcode ?? '(none yet)'}`,
        `Requested by:  ${job.requested_by}`,
        `Created:       ${job.created_at}`
    ];
    if (job.error_code) {
        lines.push(`Error:         ${job.error_code}`,
            'It may still have reached the mainframe: check SDSF.');
    }
    if (job.parity) {
        lines.push('',
            `Compared with the sandbox COBOL results: ${job.parity.verdict.toUpperCase()}`,
            `Channels: ${job.parity.channels.join(', ')}`);
        for (const diff of job.parity.diffs) {
            lines.push(
                `  ${diff.channel}${diff.line === null ? '' : ` line ${diff.line}`}: ` +
                `expected ${JSON.stringify(diff.expected)}, ` +
                `got ${JSON.stringify(diff.actual)}`);
        }
    }
    for (const file of job.spool) {
        lines.push('', `----- ${file.stepname} ${file.ddname} -----`, file.content);
        if (file.truncated) {
            lines.push('(cut off by the backend)');
        }
    }
    return lines.join('\n') + '\n';
}
