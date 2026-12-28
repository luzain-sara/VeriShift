import * as vscode from 'vscode';
import { ApiError } from '../api/request';
import { datasetKind } from '../services/copybooks';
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
        let result;
        try {
            await configuredHost();
            result = await api.testMainframe();
        } catch (error) {
            // An earlier success no longer says anything about now.
            mainframe.refresh();
            throw error;
        }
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

    /** For a backend that cannot read a member: a copy, only if agreed. */
    const openThroughImport = async (
        dataset: string, member: string, copybook: boolean
    ) => {
        const agreed = await vscode.window.showWarningMessage(
            `Keep a copy of ${dataset}(${member}) to open it?`,
            {
                modal: true,
                detail: 'This backend cannot show a member without storing ' +
                    `it. A copy goes into the "${PREVIEW_PROJECT}" project.`
            },
            'Copy and open');
        if (!agreed) {
            return;
        }
        const project =
            (await api.list()).find((item) => item.name === PREVIEW_PROJECT) ??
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
    };

    const openMember = context.register(
        'verishift.openMember', async (dataset: string, member: string) => {
            const kind = datasetKind(dataset);
            const copybook = kind === 'copybook';
            const suffix = copybook ? '.cpy' : kind === 'jcl' ? '.jcl' : '.cbl';
            try {
                await context.documents.openMember(dataset, member, suffix);
            } catch (error) {
                // VS Code wraps errors from a document, so ask the backend.
                const reason = await api.member(dataset, member)
                    .then(() => error, (direct) => direct);
                if (!(reason instanceof ApiError) ||
                    reason.code !== 'route_missing') {
                    throw reason;
                }
                await openThroughImport(dataset, member, copybook);
            }
        });

    const openUssFile = context.register(
        'verishift.openUssFile', async (path: string) => {
            try {
                await context.documents.openUssFile(path);
            } catch (error) {
                throw await api.ussFile(path)
                    .then(() => error, (direct) => direct);
            }
        });

    const copyName = context.register(
        'verishift.copyName', async (item: vscode.TreeItem) => {
            const argument = item?.command?.arguments;
            const name = argument?.length === 2
                ? `${argument[0]}(${argument[1]})`
                : String(item?.tooltip ?? '');
            await vscode.env.clipboard.writeText(name);
        });

    return [test, importMembers, openMember, openUssFile, copyName];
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
