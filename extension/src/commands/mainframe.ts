import * as vscode from 'vscode';
import { ApiError } from '../api/request';
import { datasetKind } from '../services/copybooks';
import { notPartitioned } from '../services/datasets';
import { memberKind } from '../services/discovery';
import { decodeContent, saveMember } from '../services/memberFile';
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
                        (source.members?.join(', ') ?? 'the whole dataset')).join('\n') +
                        (sources.some((source) => source.kind !== 'data')
                            ? '\nThe source files form a new snapshot of the project.' : '') +
                        (sources.some((source) => source.kind === 'data')
                            ? '\nData is stored as bytes. Workflows cannot use it yet.' : '')
                },
                'Import'
            );
            if (!confirmed) {
                return;
            }
            const result = await api.importMainframe(item.project.id, sources);
            projects.refresh();
            const data = result.data_artifacts ?? [];
            const parts = [
                ...(result.snapshot ? [`${result.files.length} source members`] : []),
                ...(data.length ? [`${data.length} data artifacts (` +
                    `${data.reduce((sum, item) => sum + item.byte_length, 0)} bytes, ` +
                    'not used by workflows yet)'] : [])
            ];
            vscode.window.showInformationMessage(result.created
                ? `Imported ${parts.join(' and ')}.`
                : 'This was already imported. Nothing changed.');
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
            project.id, snapshot!.id, // a program or copybook import has one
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

    const saveToWorkspace = context.register(
        'verishift.saveMember', async (item: vscode.TreeItem) => {
            const argument = (item?.command?.arguments ?? []) as string[];
            // A sequential dataset has a name and no member.
            const flat = item?.contextValue === 'verishift.sequentialDataset';
            const dataset = flat ? String(item.label) : argument[0];
            const member = flat ? '' : argument[1];
            if (!dataset || !flat && !member) {
                throw new Error(
                    'Right-click a member or sequential dataset in the Data Sets view.');
            }
            const name = member ? `${dataset}(${member})` : dataset;
            const host = await configuredHost();
            // Source is kept as text; anything else byte for byte.
            const bytesOnly = flat || datasetKind(dataset) === 'other';
            let text: string | Buffer;
            let suffix: string;
            let details = {};
            if (bytesOnly) {
                const answer = await api.datasetContent(dataset, member || undefined,
                    // Undefined record formats have no records to keep.
                    /^U/.test(String(item.description).split(' ')[1] ?? '') ? 'binary' : 'record');
                text = decodeContent(answer);
                suffix = '.bin';
                const { content: _, ...rest } = answer;
                details = rest;
            } else {
                text = await api.member(dataset, member);
                suffix = { jcl: '.jcl', cobol: '.cbl', copybook: '.cpy', data: '.txt' }[
                    memberKind(dataset, text)];
            }
            const [folder] = await vscode.window.showOpenDialog({
                title: `Folder to save ${name} in`,
                openLabel: 'Save here',
                canSelectFolders: true,
                canSelectFiles: false,
                defaultUri: vscode.workspace.workspaceFolders?.[0]?.uri
            }) ?? [];
            if (!folder) {
                return;
            }
            const reference = { dataset, member, host, backend: context.api.baseUrl };
            let saved = await saveMember(
                folder.fsPath, reference, suffix, text, false, details);
            if (!saved) {
                const keep = await vscode.window.showWarningMessage(
                    `${member || dataset}${suffix} is already there with different content.`,
                    { modal: true, detail: 'The existing file is not changed.' },
                    'Save as a copy');
                if (!keep) {
                    return;
                }
                saved = (await saveMember(
                    folder.fsPath, reference, suffix, text, true, details))!;
            }
            vscode.window.showInformationMessage(saved.unchanged
                ? `Already saved: ${saved.file}`
                : `Saved ${saved.file}, with its source reference beside it.`);
        });

    const explainDataset = context.register(
        'verishift.explainDataset', async (message: string) => {
            vscode.window.showInformationMessage(message);
        });

    return [test, importMembers, openMember, openUssFile, copyName,
        saveToWorkspace, explainDataset];
}

/** Dataset, members and kind, repeated until done. Undefined if cancelled. */
async function chooseSources(
    context: CommandContext
): Promise<MainframeSource[] | undefined> {
    const api = context.api.projects;
    const datasets = await api.datasets();
    // VSAM and archived datasets cannot be read at all.
    const libraries = datasets.names.filter((name) =>
        (notPartitioned(datasets, name)?.organization ?? 'sequential') === 'sequential');
    if (libraries.length === 0) {
        throw new Error('No allowed datasets are visible.');
    }
    const more = (truncated: boolean) =>
        truncated ? ' (list cut off, there may be more)' : '';
    const sources: MainframeSource[] = [];

    while (sources.length < MAX_SOURCES) {
        const dataset = await vscode.window.showQuickPick(libraries, {
            title: 'Choose a dataset' + more(datasets.truncated),
            ignoreFocusOut: true
        });
        if (!dataset) {
            return undefined;
        }
        if (notPartitioned(datasets, dataset)) {
            sources.push({ dataset, kind: 'data' });
        } else {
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
                ['program', 'copybook', 'data'],
                { title: `What are these members of ${dataset}?`, ignoreFocusOut: true });
            if (!kind) {
                return undefined;
            }
            sources.push({
                dataset,
                members: chosen,
                kind: kind as MainframeSource['kind']
            });
        }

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
