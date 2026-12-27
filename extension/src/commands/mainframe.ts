import * as vscode from 'vscode';
import { MainframeSource } from '../models/project';
import { MainframeViews } from '../views/MainframeProvider';
import { ProjectItem, ProjectsProvider } from '../views/ProjectsProvider';
import { CommandContext } from './context';

// Members opened from the side bar are kept here, so that opening one does
// not replace the files of a real project.
const PREVIEW_PROJECT = 'Mainframe preview';

// The backend's limit for one import (routers/mainframe.py).
const MAX_SOURCES = 20;

export function registerMainframe(
    context: CommandContext,
    projects: ProjectsProvider,
    mainframe: MainframeViews
): vscode.Disposable[] {
    const api = context.api.projects;

    /** The host, or an error that says what is not set up. */
    const configuredHost = async () => {
        const status = await api.mainframeStatus();
        if (!status.configured) {
            throw new Error(
                'No mainframe is configured on the backend: ' +
                (status.problem ?? 'no profile'));
        }
        return status.host ?? 'the mainframe';
    };

    const test = context.register('verishift.testMainframe', async () => {
        await configuredHost();
        const result = await api.testMainframe();
        mainframe.showSignedIn(result.host);
        vscode.window.showInformationMessage(
            `The backend signed in to ${result.host}. ` +
            `${result.datasets_visible} allowed datasets are visible.`);
    });

    const importMembers = context.register(
        'verishift.importMainframe', async (item) => {
            if (!(item instanceof ProjectItem)) {
                throw new Error('Right-click a project in the Projects view.');
            }
            const host = await configuredHost();
            const sources = await chooseSources(context);
            if (!sources) {
                return;
            }
            const confirmed = await vscode.window.showWarningMessage(
                `Import into "${item.project.name}" from ${host}?`,
                {
                    modal: true,
                    detail: sources.map((source) =>
                        `${source.dataset} (${source.kind}): ` +
                        source.members.join(', ')).join('\n') +
                        '\nThe files form a new snapshot of the project.'
                },
                'Import'
            );
            if (!confirmed) {
                return;
            }
            const result = await api.importMainframe(item.project.id, sources);
            projects.refresh();
            vscode.window.showInformationMessage(result.created
                ? `Imported ${result.files.length} members.`
                : 'These members were already imported. Nothing changed.');
        });

    // The backend has no route that only reads a member, so the member is
    // imported into a project of its own and shown from there.
    const openMember = context.register(
        'verishift.openMember', async (dataset: string, member: string) => {
            const copybook = /(CPY|COPY|COPYLIB)$/i.test(dataset);
            await vscode.window.withProgress(
                {
                    location: vscode.ProgressLocation.Notification,
                    title: `Opening ${dataset}(${member})`
                },
                async () => {
                    const project =
                        (await api.list()).find(
                            (item) => item.name === PREVIEW_PROJECT) ??
                        await api.create(PREVIEW_PROJECT);
                    const { snapshot } = await api.importMainframe(project.id, [{
                        dataset,
                        members: [member],
                        kind: copybook ? 'copybook' : 'program'
                    }]);
                    projects.refresh();
                    await context.documents.openProjectFile(
                        project.id, snapshot.id,
                        `${dataset.toUpperCase()}/${member.toUpperCase()}` +
                        (copybook ? '.cpy' : '.cbl'));
                });
        });

    return [test, importMembers, openMember];
}

/** Dataset, members and kind, repeated until done. Undefined if cancelled. */
async function chooseSources(
    context: CommandContext
): Promise<MainframeSource[] | undefined> {
    const api = context.api.projects;
    const datasets = await api.datasets();
    if (datasets.names.length === 0) {
        throw new Error('No allowed datasets are visible.');
    }
    const more = (truncated: boolean) =>
        truncated ? ' (list cut off, there may be more)' : '';
    const sources: MainframeSource[] = [];

    while (sources.length < MAX_SOURCES) {
        const dataset = await vscode.window.showQuickPick(datasets.names, {
            title: 'Choose a dataset' + more(datasets.truncated),
            ignoreFocusOut: true
        });
        if (!dataset) {
            return undefined;
        }
        const members = await api.members(dataset);
        if (members.names.length === 0) {
            throw new Error(`${dataset} has no members.`);
        }
        const chosen = await vscode.window.showQuickPick(members.names, {
            title: `Members of ${dataset}` + more(members.truncated),
            canPickMany: true,
            ignoreFocusOut: true
        });
        if (!chosen?.length) {
            return undefined;
        }
        const kind = await vscode.window.showQuickPick(
            ['program', 'copybook'],
            { title: `What are these members of ${dataset}?`, ignoreFocusOut: true });
        if (!kind) {
            return undefined;
        }
        sources.push({
            dataset,
            members: chosen,
            kind: kind as MainframeSource['kind']
        });

        const next = await vscode.window.showQuickPick(
            ['Import now', 'Add another dataset'],
            { title: 'Anything else?', ignoreFocusOut: true });
        if (!next) {
            return undefined;
        }
        if (next === 'Import now') {
            break;
        }
    }
    return sources;
}
