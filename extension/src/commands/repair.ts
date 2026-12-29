import * as vscode from 'vscode';
import { ApiError, errorMessage } from '../api/request';
import { CandidateVersion, RepairProposal, VerificationReport } from '../models/run';
import { candidateSha } from '../services/candidate';
import { originLabel, repairFailure } from '../services/provenance';
import { currentReport } from '../views/runDetails';
import { CommandContext } from './context';

const POLL_MS = 1500;
const SCHEME = 'verishift-candidate';

/**
 * Repair proposals and candidate versions of a single-program run. Connect only
 * asks the backend: it never writes, judges or approves a repair itself.
 */
export function registerRepair(
    context: CommandContext,
    pollMs = POLL_MS
): vscode.Disposable[] {
    // Read-only documents, so a comparison never asks to be saved.
    const shown = new Map<string, string>();
    const provider = vscode.workspace.registerTextDocumentContentProvider(SCHEME, {
        provideTextDocumentContent: (uri) => shown.get(uri.path) ?? ''
    });
    const readOnly = (content: string) => {
        const path = `/${shown.size + 1}/candidate.py`;
        shown.set(path, content);
        return vscode.Uri.from({ scheme: SCHEME, path });
    };
    const show = async (left: string, right: string, title: string) => {
        await vscode.commands.executeCommand(
            'vscode.diff', readOnly(left), readOnly(right), title);
    };

    /** A backend without a model does not queue the check itself; ask for it. */
    const verify = async (id: number, sha: string, reverification: string) => {
        if (reverification !== 'queued') {
            try {
                await context.api.reverify(id, sha);
            } catch (error) {
                await context.refresh();
                vscode.window.showWarningMessage(
                    `Run ${id} has a new version, but it is NOT verified: ` +
                    `${errorMessage(error)}`);
                return;
            }
        }
        await context.refresh();
        context.followIfActive(id, await context.api.getRun(id));
    };

    /** A backend without the route answers 404 with no code of its own. */
    const supported = async <T>(call: Promise<T>): Promise<T> => {
        try {
            return await call;
        } catch (error) {
            if (error instanceof ApiError && error.status === 404 && !error.code) {
                throw new Error('This backend does not support this. Nothing was changed.');
            }
            throw error;
        }
    };

    const wait = async (id: number, proposal: RepairProposal) => vscode.window.withProgress(
        {
            location: vscode.ProgressLocation.Notification,
            title: `VeriShift: asking for a repair of run ${id}`,
            cancellable: true
        },
        async (_progress, token) => {
            let current = proposal;
            while (current.status === 'generating') {
                if (token.isCancellationRequested) {
                    const editor = await context.askReviewer();
                    if (editor !== undefined) {
                        return context.api.cancelRepair(id, current.id, editor);
                    }
                    return current;
                }
                await new Promise((done) => setTimeout(done, pollMs));
                current = (await context.api.getRepairs(id))
                    .find((item) => item.id === proposal.id) ?? current;
            }
            return current;
        });

    const repair = context.register('verishift.repair', async (item) => {
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        const run = await context.api.getRun(id);
        const sha = candidateSha(run.python_source);
        if (!sha) {
            throw new Error(`Run ${id} has no Python candidate yet.`);
        }

        // An open proposal for this Python is shown again, not asked for twice.
        let proposal = (await supported(context.api.getRepairs(id))).find((entry) =>
            entry.base_sha256 === sha && ['proposed', 'generating'].includes(entry.status));
        if (!proposal) {
            const evidence = await context.api.getEvidence(id);
            const found = evidence.stale ? undefined
                : currentReport<VerificationReport>(evidence, 'verification');
            if (!found || found.total - found.matched <= 0) {
                vscode.window.showInformationMessage(
                    `Run ${id}: no discrepancy has been detected, so there is ` +
                    'nothing to repair.');
                return;
            }
            const confirmed = await vscode.window.showWarningMessage(
                `Ask the backend to repair the Python of "${run.name}" (run ${id})?`,
                {
                    modal: true,
                    detail: `${found.total - found.matched} of ${found.total} test cases ` +
                        'did not match. The backend sends the programs and these results ' +
                        'to its AI model. A proposal changes nothing until you apply it.'
                },
                'Ask for a repair');
            if (!confirmed) {
                return;
            }
            proposal = await context.api.proposeRepair(id, sha);
        }
        proposal = await wait(id, proposal);

        if (proposal.status !== 'proposed') {
            vscode.window.showWarningMessage(`VeriShift run ${id}: ` +
                (proposal.status === 'failed' ? repairFailure(proposal.error_code)
                    : `the repair proposal is ${proposal.status}. Nothing changed.`));
            return;
        }
        const proposed = proposal.proposed_source ?? '';
        await show(run.python_source!, proposed,
            `Run ${id}: current Python and proposed repair`);
        const choice = await vscode.window.showInformationMessage(
            `Repair proposal ${proposal.id} for run ${id}, not verified. ` +
            `Model: ${proposal.model ?? 'not reported'}. ` +
            `Candidate ${proposal.proposed_sha256?.slice(0, 12)}. ` +
            `${proposal.reason ?? ''}`,
            'Apply and re-verify', 'Reject proposal');
        if (!choice) {
            return;
        }
        const editor = await context.askReviewer();
        if (editor === undefined) {
            return;
        }
        if (choice === 'Reject proposal') {
            await context.api.rejectRepair(id, proposal.id, editor);
            vscode.window.showInformationMessage(
                `Proposal ${proposal.id} was rejected. The Python is unchanged.`);
            return;
        }
        // The backend refuses if the Python is no longer the one compared.
        const applied = await context.api.applyRepair(id, proposal.id, {
            editor, expected_candidate_sha256: sha, comment: 'Applied in VS Code'
        });
        await verify(id, proposal.proposed_sha256!, applied.reverification);
    });

    const versions = context.register('verishift.versions', async (item) => {
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        const list = await supported(context.api.getVersions(id));
        if (!list.versions.length) {
            throw new Error(`Run ${id} has no candidate versions yet.`);
        }
        const isCurrent = (version: CandidateVersion) =>
            version.version === list.current_version;
        const picked = await vscode.window.showQuickPick(
            [...list.versions].reverse().map((version) => ({
                label: `Version ${version.version}` + (isCurrent(version) ? ' (current)' : ''),
                description: originLabel(version.origin),
                detail: `${version.candidate_sha256.slice(0, 12)}  ${version.created_at}`,
                version
            })),
            { title: `Python versions of run ${id}`, ignoreFocusOut: true });
        if (!picked) {
            return;
        }
        const { version } = picked;
        const action = await vscode.window.showQuickPick(
            isCurrent(version) ? ['Open', 'Compare with another version']
                : ['Compare with current', 'Open', 'Restore'],
            { title: picked.label, ignoreFocusOut: true });
        if (action === 'Open') {
            await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(
                { language: 'python', content: version.python_source }), { preview: false });
        } else if (action === 'Compare with another version') {
            const other = await vscode.window.showQuickPick(
                list.versions.filter((entry) => !isCurrent(entry)).map((entry) => ({
                    label: `Version ${entry.version}`,
                    description: originLabel(entry.origin), entry
                })),
                { title: 'Compare with', ignoreFocusOut: true });
            if (other) {
                await show(other.entry.python_source, version.python_source,
                    `Run ${id}: version ${other.entry.version} and version ${version.version}`);
            }
        } else if (action === 'Compare with current') {
            const current = list.versions.find(isCurrent);
            if (current) {
                await show(version.python_source, current.python_source,
                    `Run ${id}: version ${version.version} and current`);
            }
        } else if (action === 'Restore') {
            const confirmed = await vscode.window.showWarningMessage(
                `Restore version ${version.version} of run ${id}?`,
                {
                    modal: true,
                    detail: 'It becomes a new, unverified version. Nothing is deleted.'
                },
                'Restore');
            if (!confirmed) {
                return;
            }
            const editor = await context.askReviewer();
            if (editor === undefined) {
                return;
            }
            const restored = await context.api.restoreVersion(id, version.version, {
                editor, expected_candidate_sha256: list.current_candidate_sha256
            });
            vscode.window.showInformationMessage(
                `Version ${version.version} was restored as a new version.`);
            await verify(id, version.candidate_sha256, restored.reverification);
        }
    });

    return [repair, versions, provider];
}
