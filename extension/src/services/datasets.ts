// What kind of dataset a name stands for, when the backend says. No 'vscode' import.
import type { DatasetDetail, MainframeList } from '../models/project';

/**
 * The attributes of a dataset that must not be listed as having members, or
 * undefined. Undefined also when the backend sends no attributes.
 */
export function notPartitioned(list: MainframeList, name: string) {
    const item = list.details?.find((entry) => entry.name === name);
    if (!item) {
        return undefined;
    }
    const organization = item.organization ??
        (!item.dsorg || item.dsorg.startsWith('PO') ? 'partitioned'
            : item.dsorg.startsWith('PS') ? 'sequential' : 'unsupported');
    return organization === 'partitioned' ? undefined : { ...item, organization };
}

export function explainNotPartitioned(name: string, item: DatasetDetail): string {
    const format = [item.recfm, item.lrecl].filter(Boolean).join(' ');
    const about = `${name}${format ? ` (${format})` : ''}`;
    if (item.organization === 'sequential') {
        return `${about} is a sequential dataset. It has no members. Right-click it ` +
            'and choose Save to Workspace to keep its exact bytes.';
    }
    return `${about} has ${item.organization === 'unknown'
        ? 'no reported organization (it may be archived)'
        : `organization ${item.dsorg}`}, so VeriShift cannot retrieve it.`;
}
