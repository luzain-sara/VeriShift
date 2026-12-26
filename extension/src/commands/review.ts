import * as vscode from 'vscode';
import { ApiError } from '../api/request';
import { candidateSha } from '../services/candidate';
import { describeRun } from '../views/runDetails';
import { CommandContext } from './context';

interface EditSession {
    runId: number;
    /** The candidate the user started from, to notice someone else's edit. */
    base: string;
}

const lf = (text: string) => text.replace(/\r\n/g, '\n');

export function registerReview(context: CommandContext): vscode.Disposable[] {
    const edits = new Map<string, EditSession>();
    // package.json shows the submit button only for these documents.
    const publishEdits = () => vscode.commands.executeCommand(
        'setContext', 'verishift.editedDocuments', [...edits.keys()]);

    const accept = context.register('verishift.accept', async (item) => {
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        const [run, evidence] = await Promise.all([
            context.api.getRun(id),
            context.api.getEvidence(id)
        ]);
        const results = describeRun(run, evidence)
            .filter((row) => row.shows === 'evidence')
            .map((row) => `${row.label}: ${row.description}`);

        const confirmed = await vscode.window.showWarningMessage(
            `Accept the Python of "${run.name}" (run ${id})?`,
            {
                modal: true,
                detail: [
                    ...results,
                    '',
                    'Matching outputs do not prove that the programs are ' +
                    'equivalent. Your decision is recorded.'
                ].join('\n')
            },
            'Accept'
        );
        if (!confirmed) {
            return;
        }
        const reviewer = await context.askReviewer();
        if (reviewer === undefined) {
            return;
        }

        const latest = await context.api.getRun(id);
        if (latest.python_source !== run.python_source) {
            await context.refresh();
            throw new Error(
                'The Python changed while you were deciding. ' +
                'Nothing was recorded; look at the new version first.'
            );
        }
        // A completed run is not necessarily eligible: the backend decides.
        try {
            await context.api.addReview(id, {
                reviewer,
                decision: 'approve',
                comment: '',
                expected_candidate_sha256: candidateSha(run.python_source)
            });
        } catch (error) {
            if (!(error instanceof ApiError) || error.status !== 409) {
                throw error;
            }
            await context.refresh();
            // A dialog, so that a long list of reasons is not cut off.
            await vscode.window.showErrorMessage(
                `Run ${id} was not accepted.`,
                { modal: true, detail: error.message.replace(/; /g, ';\n') });
            return;
        }
        await context.refresh();
        vscode.window.showInformationMessage(`Run ${id} was accepted.`);
    });

    const reject = context.register('verishift.reject', async (item) => {
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        // The version the user is rejecting.
        const run = await context.api.getRun(id);
        const comment = await vscode.window.showInputBox({
            title: `Reject run ${id}`,
            prompt: 'Why is this Python rejected?',
            ignoreFocusOut: true,
            validateInput: (value) =>
                value.trim() ? undefined : 'Enter a reason'
        });
        if (comment === undefined) {
            return;
        }
        const reviewer = await context.askReviewer();
        if (reviewer === undefined) {
            return;
        }
        await context.api.addReview(id, {
            reviewer,
            decision: 'reject',
            comment: comment.trim(),
            expected_candidate_sha256: candidateSha(run.python_source)
        });
        await context.refresh();
        vscode.window.showInformationMessage(`Run ${id} was rejected.`);
    });

    const edit = context.register('verishift.editPython', async (item) => {
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        const run = await context.api.getRun(id);
        if (!run.python_source) {
            throw new Error(`Run ${id} has no Python candidate yet.`);
        }
        const document = await vscode.workspace.openTextDocument({
            language: 'python',
            content: run.python_source
        });
        edits.set(document.uri.toString(),
            { runId: id, base: run.python_source });
        await publishEdits();
        await vscode.window.showTextDocument(document, { preview: false });
        vscode.window.showInformationMessage(
            `Editing a copy of the Python of run ${id}. When you are done, ` +
            'click the upload button at the top right of the editor.'
        );
    });

    const submit = context.register('verishift.submitPython', async () => {
        const document = vscode.window.activeTextEditor?.document;
        const session = document && edits.get(document.uri.toString());
        if (!document || !session) {
            throw new Error(
                'This file is not linked to a run. ' +
                'Use "Edit Python" on a run first.'
            );
        }
        const source = lf(document.getText());
        if (source === lf(session.base)) {
            throw new Error('You have not changed the Python yet.');
        }
        if (!source.trim()) {
            throw new Error('The Python is empty.');
        }

        const { runId } = session;
        const confirmed = await vscode.window.showWarningMessage(
            `Replace the Python of run ${runId}?`,
            {
                modal: true,
                detail: 'The current verification results are cleared, ' +
                    'and the new version must be verified again.'
            },
            'Replace'
        );
        if (!confirmed) {
            return;
        }
        const editor = await context.askReviewer();
        if (editor === undefined) {
            return;
        }
        const current = await context.api.getRun(runId);
        if (current.python_source !== session.base) {
            throw new Error(
                `The Python of run ${runId} was changed by someone else. ` +
                'Nothing was sent; start again with "Edit Python".'
            );
        }

        const result = await context.api.editCandidate(runId, {
            python_source: source,
            editor,
            comment: 'Edited in VS Code',
            expected_candidate_sha256: candidateSha(session.base)
        });
        session.base = source;
        await context.refresh();

        if (result.reverification === 'queued') {
            context.followIfActive(runId, result.run);
        } else {
            vscode.window.showWarningMessage(
                `The Python of run ${runId} was replaced, but it is NOT ` +
                'verified: this backend has no verification pipeline.'
            );
        }
    });

    // The backend has no separate re-run route. Saving the same Python again
    // clears the results and queues verification.
    const rerun = context.register('verishift.rerun', async (item) => {
        const id = await context.pickRunId(item);
        if (id === undefined) {
            return;
        }
        const run = await context.api.getRun(id);
        if (!run.python_source) {
            throw new Error(`Run ${id} has no Python to verify yet.`);
        }
        const confirmed = await vscode.window.showWarningMessage(
            `Verify run ${id} again?`,
            {
                modal: true,
                detail: 'The current results and any approval are cleared, ' +
                    'and a "needs changes" entry is added to the history.\n' +
                    'If the backend has no verification pipeline, nothing ' +
                    'will run and the run stays unverified.'
            },
            'Verify Again'
        );
        if (!confirmed) {
            return;
        }
        const editor = await context.askReviewer();
        if (editor === undefined) {
            return;
        }
        const result = await context.api.editCandidate(id, {
            python_source: run.python_source,
            editor,
            comment: 'Verification re-run requested from VS Code',
            expected_candidate_sha256: candidateSha(run.python_source)
        });
        await context.refresh();
        if (result.reverification === 'queued') {
            context.followIfActive(id, result.run);
        } else {
            vscode.window.showWarningMessage(
                `Run ${id} is now unverified: this backend has no ` +
                'verification pipeline.');
        }
    });

    const closed = vscode.workspace.onDidCloseTextDocument((document) => {
        if (edits.delete(document.uri.toString())) {
            void publishEdits();
        }
    });

    return [accept, reject, edit, submit, rerun, closed];
}
