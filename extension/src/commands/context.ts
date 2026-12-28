import * as vscode from 'vscode';
import { VeriShiftApiClient } from '../api/client';
import { errorMessage } from '../api/request';
import { isActive, watchRun } from '../services/runWatcher';
import { RunSourceProvider } from '../views/RunSourceProvider';
import { RunItem, VerificationRunsProvider } from '../views/VerificationRunsProvider';

const POLL_INTERVAL_MS = 1500;

/** What the commands share. */
export class CommandContext {
    constructor(
        readonly api: VeriShiftApiClient,
        readonly runs: VerificationRunsProvider,
        readonly documents: RunSourceProvider,
        readonly state: vscode.Memento
    ) {}

    /** Registers a command that shows its errors to the user. */
    register(
        name: string,
        action: (...args: any[]) => Promise<void>
    ): vscode.Disposable {
        return vscode.commands.registerCommand(name, async (...args) => {
            try {
                await action(...args);
            } catch (error) {
                vscode.window.showErrorMessage(
                    `VeriShift: ${errorMessage(error)}`
                );
            }
        });
    }

    /** The run that was right-clicked, or one the user picks from a list. */
    async pickRunId(argument: unknown): Promise<number | undefined> {
        // The Assurance panel passes the number of the run it shows.
        if (typeof argument === 'number') {
            return argument;
        }
        if (argument instanceof RunItem) {
            return argument.run.id;
        }
        const runs = await this.api.getRuns();
        if (runs.length === 0) {
            throw new Error('There are no runs yet.');
        }
        const picked = await vscode.window.showQuickPick(
            runs.map((run) => ({
                label: run.name || `Run ${run.id}`,
                description: `run ${run.id}, ${run.status}`,
                id: run.id
            })),
            { placeHolder: 'Choose a run' }
        );
        return picked?.id;
    }

    /** Asks who is deciding; the last answer is suggested next time. */
    async askReviewer(): Promise<string | undefined> {
        const name = await vscode.window.showInputBox({
            title: 'Your name',
            prompt: 'Recorded in the review history of the run',
            value: this.state.get<string>('reviewerName', ''),
            ignoreFocusOut: true,
            validateInput: (value) =>
                !value.trim() ? 'Enter your name'
                    : value.trim().length > 100 ? 'At most 100 characters'
                    : undefined
        });
        if (name === undefined) {
            return undefined;
        }
        await this.state.update('reviewerName', name.trim());
        return name.trim();
    }

    async refresh(): Promise<void> {
        await this.runs.refresh();
        this.documents.refreshOpenDocuments();
    }

    /** Shows progress until the run finishes, then offers its results. */
    async follow(runId: number): Promise<void> {
        const status = await vscode.window.withProgress(
            {
                location: vscode.ProgressLocation.Notification,
                title: `VeriShift run ${runId}`,
                cancellable: true
            },
            (progress, token) => watchRun({
                getProgress: () => this.api.getProgress(runId),
                onProgress: ({ status, progress: p }) => progress.report({
                    message: p
                        ? [p.stage.replace(/_/g, ' '), p.message]
                            .filter(Boolean).join(': ')
                        : status
                }),
                isCancelled: () => token.isCancellationRequested,
                wait: () => new Promise((done) =>
                    setTimeout(done, POLL_INTERVAL_MS))
            })
        );
        await this.refresh();

        if (status === undefined) {
            vscode.window.showInformationMessage(
                `Run ${runId} continues on the backend. ` +
                'Refresh Verification Runs to see how it is going.'
            );
            return;
        }

        const message = `VeriShift run ${runId}: ${status}.`;
        const buttons = ['View Evidence', 'Compare'];
        const choice = status === 'completed'
            ? await vscode.window.showInformationMessage(message, ...buttons)
            : await vscode.window.showWarningMessage(message, buttons[0]);
        if (choice) {
            await this.documents.open(
                runId, choice === 'Compare' ? 'compare' : 'evidence');
        }
    }

    /** Follows the run in the background if the backend is working on it. */
    followIfActive(runId: number, run: Parameters<typeof isActive>[0]): boolean {
        if (!isActive(run)) {
            return false;
        }
        this.follow(runId).catch((error) => {
            vscode.window.showErrorMessage(`VeriShift: ${errorMessage(error)}`);
        });
        return true;
    }
}
