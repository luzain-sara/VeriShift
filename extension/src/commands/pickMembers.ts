import * as vscode from 'vscode';
import { ProjectsApi } from '../api/projects';
import { datasetKind } from '../services/copybooks';
import { notPartitioned } from '../services/datasets';
import { MAX_UPLOAD_FILES } from '../services/workflow';

/** manifest.json is one of the files the backend counts. */
export const MAX_SELECTED = MAX_UPLOAD_FILES - 1;

export interface Chosen {
    dataset: string;
    member: string;
}

/**
 * Asks which libraries, then which members, so nothing is read that was not
 * chosen. Undefined when cancelled.
 */
export async function chooseMembers(
    api: ProjectsApi
): Promise<{ members: Chosen[]; warnings: string[] } | undefined> {
    const datasets = await api.datasets();
    const libraries = datasets.names.filter((name) =>
        datasetKind(name) !== 'other' && !notPartitioned(datasets, name));
    if (libraries.length === 0) {
        throw new Error('No JCL, COBOL or copybook libraries are visible.');
    }
    const warnings = datasets.truncated
        ? ['The backend shortened the dataset list.'] : [];

    const picked = await vscode.window.showQuickPick(
        libraries.map((name) => ({ label: name, description: datasetKind(name) })),
        {
            title: 'Choose the JCL and source libraries to look in',
            placeHolder: 'Tick the libraries of one application',
            canPickMany: true,
            ignoreFocusOut: true
        });
    if (!picked?.length) {
        return undefined;
    }

    const found: (Chosen & { label: string; picked?: boolean })[] = [];
    for (const { label: dataset } of picked) {
        try {
            const members = await api.members(dataset);
            if (members.truncated) {
                warnings.push(`${dataset}: the member list was shortened.`);
            }
            found.push(...members.names.map((member) =>
                ({ label: `${dataset}(${member})`, dataset, member })));
        } catch (error) {
            warnings.push(`${dataset}: ${(error as Error).message}`);
        }
    }
    if (found.length === 0) {
        throw new Error('No members to choose from. ' + warnings.join(' '));
    }

    for (;;) {
        const chosen = await vscode.window.showQuickPick(found, {
            title: `Choose members (at most ${MAX_SELECTED} of ${found.length})`,
            placeHolder: 'Type to filter; choose the jobs, their programs and copybooks',
            canPickMany: true,
            ignoreFocusOut: true
        });
        if (!chosen?.length) {
            return undefined;
        }
        if (chosen.length <= MAX_SELECTED) {
            return {
                members: chosen.map(({ dataset, member }) => ({ dataset, member })),
                warnings
            };
        }
        const again = await vscode.window.showWarningMessage(
            `${chosen.length} members are selected. The backend takes ` +
            `${MAX_UPLOAD_FILES} files, so choose at most ${MAX_SELECTED}.`,
            { modal: true }, 'Choose again');
        if (!again) {
            return undefined;
        }
        for (const item of found) {
            item.picked = chosen.includes(item);
        }
    }
}
