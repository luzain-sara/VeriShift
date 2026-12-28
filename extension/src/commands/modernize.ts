import { readFileSync } from 'node:fs';
import * as path from 'node:path';
import * as vscode from 'vscode';
import { RunSource } from '../api/client';
import { ApiError } from '../api/request';
import { TestCase, VerificationRun } from '../models/run';
import { ImportPlan, inspectProgram } from '../services/importCobol';
import { parseTestSuite } from '../services/testSuite';
import { ProjectFileItem } from '../views/ProjectsProvider';
import { CommandContext } from './context';
import { ProgramPairs } from './pair';

const COBOL_FILE = /\.(cbl|cob|cobol)$/i;

export function registerModernize(
    context: CommandContext,
    pairs: ProgramPairs
): vscode.Disposable {
    return context.register('verishift.modernize', async (uri?: vscode.Uri) => {
        const target = uri ?? vscode.window.activeTextEditor?.document.uri;
        if (!target || !COBOL_FILE.test(target.path)) {
            throw new Error('Open or right-click a .cbl, .cob or .cobol file.');
        }

        // Includes changes that are not saved yet.
        const document = await vscode.workspace.openTextDocument(target);
        const source = document.getText().replace(/\r\n/g, '\n');
        if (!source.trim()) {
            throw new Error('The COBOL file is empty.');
        }

        const name = path.posix.basename(target.path);
        if (target.scheme !== 'file') {
            await startRun(context, name, async () => ({ cobol_source: source }));
            return;
        }
        if (document.isDirty) {
            throw new Error('Save the file first, then try again.');
        }
        const plan = inspectProgram(target.fsPath);
        if (plan.missing.length) {
            throw new Error(
                `Missing copybook: ${plan.missing.join(', ')}. ` +
                'Put it next to the program or in a COPYBOOK folder.');
        }
        await startRun(context, name,
            // With copybooks, the backend needs the files as a project.
            () => plan.copybooks.length
                ? snapshotOf(context, plan)
                : Promise.resolve({ cobol_source: source }),
            async (run) => {
                await pairs.remember(target.fsPath, run);
                await pairs.open(target.fsPath);
            });
    });
}

/** Stores the program and its copybooks, and checks the backend accepts them. */
async function snapshotOf(
    context: CommandContext,
    plan: ImportPlan
): Promise<RunSource> {
    const api = context.api.projects;
    const wanted = `${plan.program} (from VS Code)`;
    const project = (await api.list()).find((item) => item.name === wanted)
        ?? await api.create(wanted);
    const files = [plan.sourcePath, ...plan.copybooks].map((file) => ({
        path: path.basename(file),
        content: readFileSync(file, 'utf8').replace(/\r\n/g, '\n')
    }));
    const { snapshot } = await api.importFiles(project.id, files);
    const module = await api.dependencies(
        project.id, snapshot.id, files[0].path);
    if (!module.supported) {
        throw new Error(module.explanation);
    }
    return {
        project_id: project.id,
        snapshot_id: snapshot.id,
        module_path: files[0].path
    };
}

export function registerModernizeModule(
    context: CommandContext
): vscode.Disposable {
    return context.register('verishift.modernizeModule', async (item) => {
        if (!(item instanceof ProjectFileItem)) {
            throw new Error('Right-click a program in the Projects view.');
        }
        const module = await context.api.projects.dependencies(
            item.projectId, item.snapshotId, item.file.path);
        if (!module.supported) {
            throw new Error(module.explanation);
        }
        // The backend takes the source, with its copybooks, from the project.
        await startRun(context, path.posix.basename(item.file.path),
            async () => ({
                project_id: item.projectId,
                snapshot_id: item.snapshotId,
                module_path: item.file.path
            }));
    });
}

async function startRun(
    context: CommandContext,
    suggestedName: string,
    /** Called only after the user has chosen to go ahead. */
    source: () => Promise<RunSource>,
    created: (run: VerificationRun) => Promise<void> = async () => {}
): Promise<void> {
    const testCases = await chooseTestCases();
    if (testCases === undefined) {
        return;
    }
    const name = await vscode.window.showInputBox({
        title: 'Name of the run',
        value: suggestedName,
        ignoreFocusOut: true,
        validateInput: (value) =>
            !value.trim() ? 'Enter a name'
                : value.length > 200 ? 'At most 200 characters'
                : undefined
    });
    if (name === undefined) {
        return;
    }

    const run = await context.api.createRun({
        name,
        ...await source(),
        ...(testCases.length ? { test_cases: testCases } : {})
    });
    await context.refresh();
    await created(run);

    // Without test cases the Engine can still translate, unverified.
    if (!testCases.length) {
        try {
            await context.api.translate(run.id);
            await context.refresh();
            context.followIfActive(run.id, await context.api.getRun(run.id));
        } catch (error) {
            if (!(error instanceof ApiError) ||
                (error.status !== 404 && error.status !== 503)) {
                throw error;
            }
            vscode.window.showWarningMessage(
                `Run ${run.id} was saved, but there is no Python: ` +
                (error.status === 404
                    ? 'this backend cannot translate on request.'
                    : error.message));
        }
        return;
    }

    if (context.followIfActive(run.id, run)) {
        return;
    }
    // Never suggest that something is running when nothing is.
    vscode.window.showWarningMessage(
        `Run ${run.id} was saved but not started: this backend ` +
        'has no AI pipeline configured (Gemini key).'
    );
}

/** The test cases, [] to save without any, or undefined when cancelled. */
async function chooseTestCases(): Promise<TestCase[] | undefined> {
    const chooseFile = 'Choose a test suite (.json)';
    const choice = await vscode.window.showQuickPick(
        [
            {
                label: chooseFile,
                detail: 'Translate to Python and verify with these test cases'
            },
            {
                label: 'Save without test cases',
                detail: 'Translate to Python only. Nothing is verified.'
            }
        ],
        {
            title: 'Modernize with VeriShift',
            placeHolder: 'Which test cases should be used?',
            ignoreFocusOut: true
        }
    );
    if (!choice) {
        return undefined;
    }
    if (choice.label !== chooseFile) {
        return [];
    }

    const [file] = await vscode.window.showOpenDialog({
        title: 'Choose a test suite',
        filters: { 'Test suite': ['json'] }
    }) ?? [];
    if (!file) {
        return undefined;
    }
    const bytes = await vscode.workspace.fs.readFile(file);
    return parseTestSuite(new TextDecoder().decode(bytes));
}
