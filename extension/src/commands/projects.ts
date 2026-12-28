import * as vscode from 'vscode';
import { Folder, collectSources } from '../services/projectFiles';
import {
    ProjectFileItem,
    ProjectItem,
    ProjectsProvider
} from '../views/ProjectsProvider';
import { CommandContext } from './context';
import { ProgramPairs } from './pair';

export function registerProjects(
    context: CommandContext,
    projects: ProjectsProvider,
    pairs: ProgramPairs
): vscode.Disposable[] {
    const create = context.register('verishift.newProject', async () => {
        const name = await vscode.window.showInputBox({
            title: 'Name of the new project',
            ignoreFocusOut: true,
            validateInput: (value) =>
                !value.trim() ? 'Enter a name'
                    : value.length > 200 ? 'At most 200 characters'
                    : undefined
        });
        if (name === undefined) {
            return;
        }
        await context.api.projects.create(name.trim());
        projects.refresh();
    });

    const refresh = vscode.commands.registerCommand(
        'verishift.refreshProjects', () => projects.refresh());

    const upload = context.register('verishift.uploadFolder', async (item) => {
        if (!(item instanceof ProjectItem)) {
            throw new Error('Right-click a project in the Projects view.');
        }
        const [root] = await vscode.window.showOpenDialog({
            title: `Folder to upload to ${item.project.name}`,
            canSelectFiles: false,
            canSelectFolders: true,
            openLabel: 'Choose Folder'
        }) ?? [];
        if (!root) {
            return;
        }
        const files = await collectSources(workspaceFolder(root));
        const confirmed = await vscode.window.showWarningMessage(
            `Upload ${files.length} COBOL files to "${item.project.name}"?`,
            {
                modal: true,
                detail: `Sent to ${context.api.baseUrl}:\n` +
                    files.slice(0, 15).map((file) => file.path).join('\n') +
                    (files.length > 15 ? '\n...' : '')
            },
            'Upload'
        );
        if (!confirmed) {
            return;
        }
        const result = await context.api.projects.importFiles(
            item.project.id, files);
        projects.refresh();
        vscode.window.showInformationMessage(result.created
            ? `Uploaded ${files.length} files.`
            : 'These files were already uploaded. Nothing changed.');
    });

    const open = context.register('verishift.openProjectFile', async (item) => {
        if (item instanceof ProjectFileItem && item.file.kind === 'program') {
            await pairs.openProject({
                projectId: item.projectId,
                snapshotId: item.snapshotId,
                path: item.file.path
            });
        } else if (item instanceof ProjectFileItem) {
            await context.documents.openProjectFile(
                item.projectId, item.snapshotId, item.file.path);
        }
    });

    const check = context.register(
        'verishift.checkDependencies', async (item) => {
            if (!(item instanceof ProjectFileItem)) {
                throw new Error('Right-click a program in the Projects view.');
            }
            const module = await context.api.projects.dependencies(
                item.projectId, item.snapshotId, item.file.path);
            await vscode.window.showInformationMessage(
                `${module.path}: ${module.explanation}`,
                {
                    modal: true,
                    detail: [
                        'Files used:',
                        ...module.used_files,
                        ...(module.issues.length ? ['', 'Notes:'] : []),
                        ...module.issues.slice(0, 15).map((issue) =>
                            `${issue.path}:${issue.line} ${issue.message}`)
                    ].join('\n')
                }
            );
        });

    return [create, refresh, upload, open, check];
}

function workspaceFolder(root: vscode.Uri): Folder {
    const uri = (path: string) =>
        path ? vscode.Uri.joinPath(root, ...path.split('/')) : root;
    return {
        list: async (path) =>
            (await vscode.workspace.fs.readDirectory(uri(path)))
                // Links are not followed, so nothing outside is picked up.
                .filter(([, type]) =>
                    !(type & vscode.FileType.SymbolicLink))
                .map(([name, type]) => ({
                    name,
                    isFolder: type === vscode.FileType.Directory
                })),
        read: async (path) => vscode.workspace.fs.readFile(uri(path))
    };
}
