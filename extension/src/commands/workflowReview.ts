// Compare, repair, re-verify and judge stored workflow runs through the backend's routes.
import * as vscode from 'vscode';
import { ProjectsApi } from '../api/projects';
import { ApiError } from '../api/request';
import {
    NewWorkflowRun, Scenario, StoredRun, WorkflowReviewState, WorkflowRunSummary
} from '../models/workflow';
import { originLabel } from '../services/provenance';
import {
    missingInputs, runFailure, runReport, scenarioFields, waitForRun
} from '../services/workflow';
import {
    approvalStatus, differences, judgementHeadline, judgementReport, newChild, parityReport,
    pythonRuns, referenceRun, refusal, replacedRun, reviewReport, short
} from '../services/workflowReview';
import { readOnlyDiff } from '../views/readOnlyDiff';

export interface Review {
    api: ProjectsApi;
    output: vscode.OutputChannel;
    diff: ReturnType<typeof readOnlyDiff>;
    projectId: number;
    snapshotId: number;
    /** How long to wait between looks for a repair whose answer was lost. */
    pollMs: number;
    askName(): Promise<string | undefined>;
    /** Edited copies not yet sent, by the run they were opened from. */
    drafts: Drafts;
}

export type Drafts = Map<number, {
    program: string; sha: string; document: vscode.TextDocument;
}>;

const print = (review: Review, text: string) => {
    review.output.appendLine(text);
    review.output.show(true);
};

const progress = <T>(title: string, task: (report: (message: string) => void) => Promise<T>) =>
    vscode.window.withProgress(
        { location: vscode.ProgressLocation.Notification, title },
        (bar) => task((message) => bar.report({ message })));

/** Creates a run, waits for it and reports it as Run and Preview do. */
export async function startRun(review: Review, run: NewWorkflowRun): Promise<WorkflowRunSummary> {
    const id = await review.api.createWorkflowRun(run);
    const done = await progress('VeriShift workflow', (report) => waitForRun(review.api, id,
        (state) => report(`run ${id}: ${state.progress.done}/${state.progress.total} steps`)));
    print(review, runReport(done));
    const failure = runFailure(done, !!run.absent_datasets);
    if (failure) {
        vscode.window.showWarningMessage(`VeriShift: ${failure}`);
    }
    return review.api.storedRun(id);
}

/** A finished run, waiting for one the backend is still working on. */
async function settled(review: Review, id: number): Promise<StoredRun> {
    await progress(`VeriShift workflow run ${id}`,
        () => waitForRun(review.api, id, () => {}));
    return review.api.storedRun(id);
}

/** Asks which Python run is meant, newest first, with the scenario each used. */
async function pickPythonRun(review: Review, title: string): Promise<StoredRun | undefined> {
    const found = pythonRuns(await review.api.workflowRuns(review.projectId), review.snapshotId)
        .slice(0, 20);
    if (!found.length) {
        throw new Error('There is no modernized Python run for these files yet. Nothing was run.');
    }
    const runs = await Promise.all(found.map((run) => review.api.storedRun(run.id)));
    const picked = await vscode.window.showQuickPick(
        runs.map((run) => ({
            label: `Run ${run.id}, scenario ${run.scenario?.id ?? 'unknown'}`,
            description: `candidate ${short(run.candidate_sha256)}, ${run.status}`,
            detail: run.scenario && missingInputs(run.scenario),
            run
        })),
        { title, ignoreFocusOut: true });
    return picked?.run;
}

export async function compare(review: Review, python?: StoredRun): Promise<void> {
    python ??= await pickPythonRun(review, 'Compare which Python run with the COBOL?');
    if (!python) {
        return;
    }
    let reference: WorkflowRunSummary | undefined =
        referenceRun(await review.api.workflowRuns(review.projectId), python);
    if (!reference) {
        const choice = await vscode.window.showInformationMessage(
            `There is no finished COBOL run of the same snapshot, plan and scenario as run ` +
            `${python.id}, so there is nothing to compare it with.`, 'Run COBOL');
        if (!choice) {
            return;
        }
        if (!python.scenario) {
            throw new Error(`Run ${python.id} has no stored inputs. Nothing was run.`);
        }
        reference = await startRun(review, {
            project_id: review.projectId, snapshot_id: review.snapshotId, side: 'cobol',
            ...scenarioFields(python.scenario), candidate_run_id: python.id
        });
    }
    const found = await review.api.workflowParity(python.id, reference.id);
    const missing = python.scenario && missingInputs(python.scenario);
    print(review, parityReport(found) + (missing ? `Inputs: ${missing}\n` : ''));

    const differs = found.steps.some((step) => step.differing.length);
    const buttons = [
        ...differs ? ['Show differences'] : [],
        ...found.verdict === 'mismatch' ? ['Repair...'] : []
    ];
    for (;;) {
        const choice = await vscode.window.showInformationMessage(
            `Run ${python.id} against the original COBOL: ${found.verdict}` +
            (found.first_divergence ? `, first divergence ${found.first_divergence}` : '') + '.',
            ...buttons);
        if (choice === 'Repair...') {
            return repair(review, python, found.reference_run_id, found.candidate_sha256);
        }
        if (choice !== 'Show differences') {
            return;
        }
        const list = differences(found,
            await review.api.storedRun(reference.id), await review.api.storedRun(python.id));
        for (;;) {
            const picked = await vscode.window.showQuickPick(
                list.map((item) => ({ label: item.label, item })),
                { title: 'Show which difference? (Esc to finish)', ignoreFocusOut: true });
            if (!picked) {
                break;
            }
            await review.diff.show(picked.item.cobol, picked.item.python,
                `${picked.item.label}: COBOL and Python`);
        }
    }
}

/** One request, never repeated. Only called for a mismatch. */
async function repair(
    review: Review, python: StoredRun, referenceId: number, candidateSha: string
): Promise<void> {
    const confirmed = await vscode.window.showWarningMessage(
        `Ask the backend to repair the Python of run ${python.id}?`,
        {
            modal: true,
            detail: 'The backend sends the program and these results to its AI model. It stores ' +
                'a new, unverified candidate and leaves this one unchanged.'
        },
        'Ask for a repair');
    if (!confirmed) {
        return;
    }
    const before = new Set((await review.api.workflowRuns(review.projectId)).map((run) => run.id));
    let childId: number;
    try {
        const made = await progress(`VeriShift: asking for a repair of run ${python.id}`,
            () => review.api.repairWorkflow(python.id, {
                reference_run_id: referenceId, expected_candidate_sha256: candidateSha
            }));
        childId = made.id;
        print(review, `Repair of run ${python.id} made run ${made.id}: program ${made.program}, ` +
            `step ${made.step_id}\nReason: ${made.reason}\n` +
            `Differed in: ${made.evidence.differs_in?.join(', ') ?? 'not reported'}\n` +
            `Candidate: ${made.previous_candidate_sha256} -> ${made.candidate_sha256}\n` +
            'Not verified and not approved.');
    } catch (error) {
        // A lost answer does not mean nothing was stored.
        const lost = error instanceof ApiError &&
            (error.kind === 'timeout' || error.kind === 'offline');
        if (!lost) {
            throw error;
        }
        const child = await progress('VeriShift: looking for the repaired run', async () => {
            for (let tries = 0; tries < 6; tries++) {
                const found = newChild(
                    await review.api.workflowRuns(review.projectId), python, before);
                if (found) {
                    return found;
                }
                await new Promise((done) => setTimeout(done, review.pollMs));
            }
            return undefined;
        });
        if (!child) {
            throw new Error('No answer to the repair request and no repaired run yet. The ' +
                'backend may still be working. Look under "Candidates and judgement" before ' +
                'you ask again. Nothing was sent twice.');
        }
        childId = child.id;
        print(review, `No answer to the repair request, but run ${child.id} was stored for it: ` +
            `candidate ${child.candidate_sha256}. Not verified and not approved.`);
    }
    const child = await settled(review, childId);
    for (const [program, source] of Object.entries(child.modules ?? {})) {
        const old = python.modules?.[program];
        if (old !== undefined && old !== source) {
            await review.diff.show(old, source, `${program}: run ${python.id} and run ${childId}`);
        }
    }
    const next = await vscode.window.showInformationMessage(
        `Run ${childId} holds the repaired Python. It is not verified on all scenarios.`,
        'Re-verify all scenarios');
    if (next) {
        await reverify(review, child);
    }
}

/** The judgement, after running whatever the backend says is missing, with its stored inputs. */
export async function reverify(review: Review, child: StoredRun): Promise<void> {
    let found = await review.api.workflowJudgement(child.id);
    if (found.missing.length) {
        const runs = await review.api.workflowRuns(review.projectId);
        const done = new Set<string>();
        for (const item of found.missing) {
            const key = `${item.scenario_sha256} ${item.candidate} ${item.side}`;
            const source = runs.find((run) => run.scenario_sha256 === item.scenario_sha256);
            const scenario = source && (await review.api.storedRun(source.id)).scenario;
            // A COBOL run serves both candidates.
            const same = item.side === 'cobol' ? `${item.scenario_sha256} cobol` : key;
            if (!scenario || done.has(same)) {
                continue;
            }
            done.add(same);
            await startRun(review, {
                project_id: review.projectId, snapshot_id: review.snapshotId, side: item.side,
                ...scenarioFields(scenario), candidate_run_id: item.candidate === 'before' ? found.parent_run_id : child.id
            });
        }
        found = await review.api.workflowJudgement(child.id);
    }
    print(review, judgementReport(found));
    const next = await vscode.window.showInformationMessage(
        `VeriShift run ${child.id}: ${judgementHeadline(found)}`, 'Review...');
    if (next) {
        await decide(review, child.id);
    }
}

/** The recorded decision in words, or why it cannot be said; "" without the route. */
export async function approvalLine(api: ProjectsApi, runId: number): Promise<string> {
    try {
        return `Approval: ${approvalStatus(await api.workflowReview(runId))}.`;
    } catch (error) {
        return error instanceof ApiError && error.status === 404 && !error.code
            ? '' : `Approval status could not be read: ${refusal(error)}`;
    }
}

/**
 * False if the user turns away from previewing a candidate. The approval status is shown
 * first. It asks when the preview matters: a replaced, rejected or accepted candidate.
 */
export async function allowPreview(
    api: ProjectsApi,
    output: vscode.OutputChannel,
    runs: WorkflowRunSummary[],
    run: WorkflowRunSummary
): Promise<boolean> {
    const status = await approvalLine(api, run.id);
    const replaced = replacedRun(runs, run);
    const name = `candidate ${short(run.candidate_sha256)}`;
    const accepted = status.startsWith('Approval: ACCEPTED');
    if (status) {
        output.appendLine(`${name}: ${status}`);
    }
    if (!replaced && !accepted && !status.startsWith('Approval: REJECTED')) {
        if (status) {
            vscode.window.showInformationMessage(`VeriShift ${name}: ${status}`);
        }
        return true;
    }
    const said = status ? [status] : [];
    if (accepted) {
        said.push('A new run of a required input cancels the acceptance until you accept again.');
    } else if (replaced) {
        try {
            const found = await api.workflowJudgement(run.id);
            output.appendLine(judgementReport(found));
            said.push(judgementHeadline(found));
        } catch (error) {
            said.push(`No judgement could be read: ${refusal(error)} Treat it as unverified.`);
        }
    }
    return await vscode.window.showWarningMessage(
        `Preview ${name}?` + (replaced
            ? ` It replaced candidate ${short(replaced.candidate_sha256)}.` : ''),
        { modal: true, detail: [...said, 'Preview is not approval.'].join('\n') },
        'Preview') === 'Preview';
}

/** Runs, with their required inputs, the sides the backend says were never run. */
async function runRequired(
    review: Review, runId: number, state: WorkflowReviewState
): Promise<void> {
    for (const blocker of state.blockers) {
        const wanted = state.required_scenarios.find(
            (item) => item.input_sha256 === blocker.input_sha256);
        if (!wanted || !['not_verified', 'no_original_run'].includes(blocker.code)) {
            continue;
        }
        // The COBOL run must have the same id and data as the Python run it is for.
        const same = blocker.code === 'no_original_run' && wanted.python_run_id
            ? (await review.api.storedRun(wanted.python_run_id)).scenario : undefined;
        const body = {
            project_id: review.projectId, snapshot_id: state.snapshot_id,
            ...scenarioFields(same ?? { ...wanted, id: wanted.scenario_id }),
            candidate_run_id: runId
        };
        if (blocker.code === 'not_verified') {
            await startRun(review, { ...body, side: 'python' });
        }
        await startRun(review, { ...body, side: 'cobol' });
    }
}

/** Accept or Reject, only as the backend allows, on exactly what was shown. */
export async function decide(review: Review, runId: number): Promise<void> {
    for (;;) {
        const state = await review.api.workflowReview(runId);
        print(review, reviewReport(state));
        const runnable = state.blockers.some(
            (item) => ['not_verified', 'no_original_run'].includes(item.code));
        const choice = await vscode.window.showInformationMessage(
            `Candidate ${short(state.candidate_sha256)}: ${approvalStatus(state)}. ` +
            (state.eligible ? 'It can be accepted.'
                : `It cannot be accepted: ${state.blockers.length} blocker(s), see the output.`),
            ...state.eligible ? ['Accept'] : [], 'Reject',
            ...runnable ? ['Run missing scenarios'] : []);
        if (!choice) {
            return;
        }
        if (choice === 'Run missing scenarios') {
            await runRequired(review, runId, state);
            continue;
        }
        const decision = choice === 'Accept' ? 'approve' : 'reject';
        const reviewer = await review.askName();
        if (reviewer === undefined) {
            return;
        }
        const comment = await vscode.window.showInputBox(
            { title: `${choice}: comment (optional)`, ignoreFocusOut: true });
        if (comment === undefined) {
            return;
        }
        try {
            await review.api.addWorkflowReview(runId, {
                reviewer, decision, comment: comment.slice(0, 2000),
                expected_candidate_sha256: state.candidate_sha256,
                expected_evidence_revision: state.evidence_revision
            });
        } catch (error) {
            if (!(error instanceof ApiError) || error.status !== 409) {
                throw error;
            }
            // Shown again from the backend; the user has to choose again.
            vscode.window.showWarningMessage(
                `VeriShift: ${refusal(error)} Nothing was recorded.`);
            continue;
        }
        const now = await review.api.workflowReview(runId);
        print(review, reviewReport(now));
        vscode.window.showInformationMessage(
            `Recorded. Candidate ${short(now.candidate_sha256)}: ${approvalStatus(now)}.`);
        return;
    }
}

/** Opens one module of a candidate as a copy to change. Nothing is sent yet. */
async function openEdit(review: Review, run: StoredRun): Promise<void> {
    const programs = Object.keys(run.modules ?? {});
    const program = programs.length === 1 ? programs[0]
        : await vscode.window.showQuickPick(programs, { title: 'Edit which program?' });
    if (!program) {
        return;
    }
    const document = await vscode.workspace.openTextDocument(
        { language: 'python', content: run.modules![program] });
    await vscode.window.showTextDocument(document, { preview: false });
    review.drafts.set(run.id, { program, document, sha: run.candidate_sha256! });
    vscode.window.showInformationMessage(
        `Change the copy of ${program}, then choose this candidate again under ` +
        '"Candidates and judgement" and pick "Submit the edit".');
}

async function submitEdit(review: Review, runId: number): Promise<void> {
    const draft = review.drafts.get(runId)!;
    if (draft.document.isClosed) {
        review.drafts.delete(runId);
        throw new Error('The edited copy was closed. Choose "Edit Python" again.');
    }
    const editor = await review.askName();
    if (editor === undefined) {
        return;
    }
    const made = await review.api.editWorkflow(runId, {
        editor, comment: 'Edited in VS Code', expected_candidate_sha256: draft.sha,
        modules: { [draft.program]: draft.document.getText().replace(/\r\n/g, '\n') }
    });
    review.drafts.delete(runId);
    print(review, `Edit of run ${runId} made run ${made.id}: ${made.changed_programs.join(', ')}\n` +
        `Candidate: ${made.previous_candidate_sha256} -> ${made.candidate_sha256}\n` +
        'Not verified and not approved.');
    await settled(review, made.id);
    const next = await vscode.window.showInformationMessage(
        `Run ${made.id} holds your edit. It has to be verified on every required scenario.`,
        'Review...');
    if (next) {
        await decide(review, made.id);
    }
}

/** Every candidate these files have, with where it came from. There is no restore route. */
export async function candidates(review: Review, scenarios: Scenario[]): Promise<void> {
    const runs = await review.api.workflowRuns(review.projectId);
    const seen = new Set<string | null | undefined>();
    // The newest run of each candidate, preferring one that finished.
    const python = pythonRuns(runs, review.snapshotId);
    const newest = [...python.filter((run) => run.status === 'completed' ||
        run.status === 'failed'), ...python].filter((run) =>
        !seen.has(run.candidate_sha256) && !!seen.add(run.candidate_sha256))
        .sort((a, b) => b.id - a.id);
    if (!newest.length) {
        throw new Error('There is no modernized Python for these files yet. Nothing was run.');
    }
    const status = new Map(await Promise.all(newest.map(async (run) =>
        [run.id, await approvalLine(review.api, run.id)] as const)));
    const picked = await vscode.window.showQuickPick(
        newest.map((run) => {
            const replaced = replacedRun(runs, run);
            return {
                label: `Candidate ${short(run.candidate_sha256)}`,
                description: `run ${run.id}, ${originLabel(run.origin)}, ${run.status}`,
                detail: (replaced
                    ? `replaced candidate ${short(replaced.candidate_sha256)} of run ${replaced.id}`
                    : 'replaced no other candidate') + `. ${status.get(run.id)}`,
                run
            };
        }),
        { title: 'Candidates of this application. Choosing one is not approval.',
            ignoreFocusOut: true });
    if (!picked) {
        return;
    }
    const { run } = picked;
    const action = await vscode.window.showQuickPick(
        ['Review: accept or reject', 'Show judgement', 'Re-verify all scenarios',
            'Compare with COBOL', 'Preview this candidate', 'Edit Python',
            ...review.drafts.has(run.id) ? ['Submit the edit'] : []],
        { title: picked.label, ignoreFocusOut: true });
    if (action === 'Review: accept or reject') {
        await decide(review, run.id);
    } else if (action === 'Edit Python') {
        await openEdit(review, await settled(review, run.id));
    } else if (action === 'Submit the edit') {
        await submitEdit(review, run.id);
    } else if (action === 'Show judgement') {
        const found = await review.api.workflowJudgement(run.id);
        print(review, judgementReport(found));
        vscode.window.showInformationMessage(`VeriShift run ${run.id}: ${judgementHeadline(found)}`);
    } else if (action === 'Re-verify all scenarios') {
        await reverify(review, await settled(review, run.id));
    } else if (action === 'Compare with COBOL') {
        await compare(review, await settled(review, run.id));
    } else if (action === 'Preview this candidate') {
        let inputs = {};
        if (scenarios.length) {
            const scenario = await vscode.window.showQuickPick(
                scenarios.map((item) =>
                    ({ label: item.id, description: missingInputs(item), item })),
                { title: 'Which input scenario?', ignoreFocusOut: true });
            if (!scenario) {
                return;
            }
            inputs = scenarioFields(scenario.item);
        }
        if (await allowPreview(review.api, review.output, runs, run)) {
            const done = await startRun(review, {
                project_id: review.projectId, side: 'python', candidate_run_id: run.id,
                ...inputs
            });
            print(review, `Preview run ${done.id} of candidate ${short(done.candidate_sha256)}. ` +
                await approvalLine(review.api, done.id));
        }
    }
}
