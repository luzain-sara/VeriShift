import * as path from 'node:path';
import * as vscode from 'vscode';
import { RunSource } from '../api/client';
import { TestCase } from '../models/run';
import { parseTestSuite } from '../services/testSuite';
import { ProjectFileItem } from '../views/ProjectsProvider';
import { CommandContext } from './context';

const COBOL_FILE = /\.(cbl|cob|cobol)$/i;

export function registerModernize(context: CommandContext): vscode.Disposable {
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

        await startRun(context, path.posix.basename(target.path),
            { cobol_source: source });
    });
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
        await startRun(context, path.posix.basename(item.file.path), {
            project_id: item.projectId,
            snapshot_id: item.snapshotId,
            module_path: item.file.path
        });
    });
}

async function startRun(
    context: CommandContext,
    suggestedName: string,
    source: RunSource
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
        ...source,
        ...(testCases.length ? { test_cases: testCases } : {})
    });
    await context.refresh();

    if (context.followIfActive(run.id, run)) {
        return;
    }
    // Never suggest that something is running when nothing is.
    vscode.window.showWarningMessage(
        testCases.length
            ? `Run ${run.id} was saved but not started: this backend ` +
              'has no AI pipeline configured (Gemini key).'
            : `Run ${run.id} was saved but not started: ` +
              'translation needs at least one test case.'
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
                detail: 'Only stores the COBOL. Nothing is translated.'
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
