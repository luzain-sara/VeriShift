import * as vscode from 'vscode';
import * as path from 'node:path';
import {
    describeImport,
    inspectProgram,
    saveImport
} from '../services/importCobol';
import { CommandContext } from './context';

export function registerImport(context: CommandContext): vscode.Disposable {
    return context.register('verishift.importCobol', async () => {
        const workspace = vscode.workspace.workspaceFolders?.[0];
        if (!workspace || !vscode.workspace.isTrusted) {
            throw new Error('Open a folder you trust first.');
        }
        const [file] = await vscode.window.showOpenDialog({
            title: 'Import a COBOL program',
            openLabel: 'Choose Program',
            filters: { COBOL: ['cbl', 'cob', 'cobol', 'CBL', 'COB'] }
        }) ?? [];
        if (!file) {
            return;
        }
        // Shown first, so the user reads it before deciding.
        await vscode.window.showTextDocument(file, { preview: true });

        const chosen = new Map<string, string>();
        let plan = inspectProgram(file.fsPath, chosen);
        for (;;) {
            const actions = plan.missing.length
                ? [`Locate ${plan.missing[0]}`, 'Import without it']
                : ['Import'];
            const action = await vscode.window.showWarningMessage(
                `Import ${plan.program}?`,
                { modal: true, detail: describeImport(plan) },
                ...actions);
            if (!action) {
                return;
            }
            if (!action.startsWith('Locate ')) {
                break;
            }
            const [copybook] = await vscode.window.showOpenDialog({
                title: `Where is copybook ${plan.missing[0]}?`,
                openLabel: 'Use This Copybook'
            }) ?? [];
            if (copybook) {
                chosen.set(plan.missing[0], copybook.fsPath);
                plan = inspectProgram(file.fsPath, chosen);
            }
        }

        const saved = await saveImport(plan, workspace.uri.fsPath, chosen);
        await vscode.window.showTextDocument(
            vscode.Uri.file(saved.source), { preview: false });
        vscode.window.showInformationMessage(
            `Imported ${plan.program} into ` +
            `${path.relative(workspace.uri.fsPath, saved.folder)}.` +
            (plan.missing.length
                ? ` Still missing: ${plan.missing.join(', ')}.` : ''));
    });
}
