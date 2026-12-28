import * as vscode from 'vscode';
import { DeploymentsApi } from '../api/deployments';
import { ProjectsApi } from '../api/projects';
import { ApiError, errorMessage, errorTitle } from '../api/request';
import { Job } from '../models/deployment';
import { UssEntry } from '../models/project';
import { DatasetKind, datasetKind } from '../services/copybooks';
import { explainNotPartitioned, notPartitioned } from '../services/datasets';

export type Section = 'datasets' | 'uss' | 'jobs';

export class MainframeItem extends vscode.TreeItem {
    constructor(
        label: string,
        icon?: string,
        /** Loads the rows under this one; a row with it can be opened. */
        readonly load?: () => Promise<vscode.TreeItem[]>
    ) {
        super(label, load
            ? vscode.TreeItemCollapsibleState.Collapsed
            : vscode.TreeItemCollapsibleState.None);
        if (icon) {
            this.iconPath = new vscode.ThemeIcon(icon);
        }
    }
}

/** What the three views share: set only by a sign-in test that succeeded. */
interface Session {
    signedIn?: { host: string; at: string };
}

/**
 * One section of the mainframe side bar. Everything goes through the backend:
 * the extension holds no mainframe credentials.
 */
export class MainframeProvider
    implements vscode.TreeDataProvider<vscode.TreeItem> {

    private readonly changed = new vscode.EventEmitter<void>();
    readonly onDidChangeTreeData = this.changed.event;

    constructor(
        private readonly section: Section,
        private readonly api: ProjectsApi,
        private readonly deployments: DeploymentsApi,
        private readonly session: Session
    ) {}

    getTreeItem(element: vscode.TreeItem): vscode.TreeItem {
        return element;
    }

    refresh(): void {
        this.changed.fire();
    }

    async getChildren(element?: vscode.TreeItem): Promise<vscode.TreeItem[]> {
        try {
            if (!element) {
                return await this.profile();
            }
            return element instanceof MainframeItem && element.load
                ? await element.load()
                : [];
        } catch (error) {
            return [warning(errorTitle(error), errorMessage(error))];
        }
    }

    /** The top row: which mainframe the backend is set up for. */
    private async profile(): Promise<vscode.TreeItem[]> {
        let status;
        try {
            status = await this.api.mainframeStatus();
        } catch (error) {
            if (error instanceof ApiError && error.status === 404) {
                return [warning('No mainframe support',
                    'This backend has no mainframe routes. ' +
                    'They need the VeriShift v2 backend.')];
            }
            throw error;
        }
        if (!status.configured) {
            const problem = status.problem ?? 'no connection profile';
            const item = warning('Not configured', problem);
            item.description = problem;
            return [item];
        }

        const item = new MainframeItem(
            status.host ?? 'mainframe', 'home', () => this.contents());
        item.collapsibleState = vscode.TreeItemCollapsibleState.Expanded;
        const { signedIn } = this.session;
        item.description = signedIn
            ? `signed in at ${signedIn.at}`
            : 'not tested';
        item.tooltip = signedIn
            ? `The backend signed in to ${signedIn.host}.`
            : 'The backend has a profile but has not signed in yet. ' +
              'Use the plug button to test it.';
        return [item];
    }

    private contents(): Promise<vscode.TreeItem[]> {
        switch (this.section) {
            case 'datasets': return this.datasets();
            case 'uss': return this.ussRoot();
            case 'jobs': return this.jobs();
        }
    }

    private async datasets(): Promise<vscode.TreeItem[]> {
        const list = await this.api.datasets();
        const { names, truncated } = list;
        const groups: [DatasetKind, string][] = [
            ['program', 'COBOL Programs'], ['copybook', 'Copybooks'],
            ['jcl', 'JCL'], ['other', 'Other']
        ];
        const rows = groups.flatMap(([kind, title]) => {
            const inGroup = names.filter((name) => datasetKind(name) === kind);
            if (inGroup.length === 0) {
                return [];
            }
            const group = new MainframeItem(title, 'symbol-folder',
                async () => inGroup.map((name) => {
                    const flat = notPartitioned(list, name);
                    return flat
                        ? flatRow(name, flat)
                        : new MainframeItem(name, 'folder', () => this.members(name));
                }));
            group.collapsibleState =
                vscode.TreeItemCollapsibleState.Expanded;
            return [group];
        });
        return listing(rows, truncated, 'No allowed datasets are visible');
    }

    private async members(dataset: string): Promise<vscode.TreeItem[]> {
        let members;
        try {
            members = await this.api.members(dataset);
        } catch (error) {
            return [warning('Members not available', `${errorMessage(error)}\n` +
                'If this is a sequential or VSAM dataset, it has no members, ' +
                'and VeriShift cannot retrieve it yet.')];
        }
        const { names, truncated } = members;
        return listing(names.map((name) => {
            const item = new MainframeItem(name, 'file-code');
            item.tooltip = `Open ${dataset}(${name})`;
            item.contextValue = 'verishift.member';
            item.command = {
                command: 'verishift.openMember',
                title: 'Open Member',
                arguments: [dataset, name]
            };
            return item;
        }), truncated, 'No members');
    }

    private async jobs(): Promise<vscode.TreeItem[]> {
        let jobs;
        try {
            jobs = await this.deployments.jobs();
        } catch (error) {
            if (error instanceof ApiError && error.status === 404) {
                return [warning('Jobs not available',
                    'This backend version has no job routes.')];
            }
            throw error;
        }
        return listing(jobs.map((job) => jobRow(job)),
            false, 'No jobs submitted yet');
    }

    private async ussRoot(): Promise<vscode.TreeItem[]> {
        let capabilities;
        try {
            capabilities = await this.api.capabilities();
        } catch (error) {
            if (error instanceof ApiError && error.status === 404) {
                return [warning('USS browsing not available',
                    'This backend version has no USS routes.')];
            }
            throw error;
        }
        const root = capabilities.uss_root;
        if (!root) {
            return [warning('USS browsing not available', capabilities.problem ??
                'No USS folder is configured on the Zowe adapter.')];
        }
        return this.folder(root);
    }

    private async folder(path: string): Promise<vscode.TreeItem[]> {
        const { entries, truncated } = await this.api.uss(path);
        return listing(
            entries.map((entry) => this.entry(path, entry)),
            truncated, 'Empty folder');
    }

    private entry(parent: string, entry: UssEntry): MainframeItem {
        const path = `${parent.replace(/\/+$/, '')}/${entry.name}`;
        const directory = entry.type === 'directory';
        const item = directory
            ? new MainframeItem(entry.name, 'folder', () => this.folder(path))
            : new MainframeItem(entry.name, 'file');
        item.tooltip = path;
        item.contextValue = 'verishift.ussEntry';
        if (!directory) {
            item.description = `${entry.size} bytes`;
        }
        if (entry.type === 'file') {
            item.command = {
                command: 'verishift.openUssFile',
                title: 'Open File',
                arguments: [path]
            };
        }
        return item;
    }
}

/** The three views, refreshed together. */
export class MainframeViews {
    private readonly session: Session = {};
    readonly datasets: MainframeProvider;
    readonly uss: MainframeProvider;
    readonly jobs: MainframeProvider;

    constructor(api: ProjectsApi, deployments: DeploymentsApi) {
        const view = (section: Section) =>
            new MainframeProvider(section, api, deployments, this.session);
        this.datasets = view('datasets');
        this.uss = view('uss');
        this.jobs = view('jobs');
    }

    refresh(): void {
        this.listeners.forEach((listener) => listener());
        this.session.signedIn = undefined;
        this.fire();
    }

    private readonly listeners: ((host?: string) => void)[] = [];

    /** Called after a sign-in test (with the host) and after a refresh. */
    onSignInChange(listener: (host?: string) => void): void {
        this.listeners.push(listener);
    }

    showSignedIn(host: string): void {
        this.listeners.forEach((listener) => listener(host));
        this.session.signedIn = { host, at: new Date().toLocaleTimeString() };
        this.fire();
    }

    changedJobs(): void {
        this.jobs.refresh();
    }

    private fire(): void {
        this.datasets.refresh();
        this.uss.refresh();
        this.jobs.refresh();
    }
}

/** A job and its output files. */
function jobRow(job: Job): MainframeItem {
    const children = async () => {
        const report = new MainframeItem('Job report', 'info');
        report.command = {
            command: 'verishift.showJob',
            title: 'Show Job',
            arguments: [job.id]
        };
        const output = job.spool.map((file, index) => {
            const row = new MainframeItem(
                `${file.stepname}:${file.ddname}`, 'file');
            row.command = {
                command: 'verishift.openSpool',
                title: 'Open Output',
                arguments: [job.id, index]
            };
            return row;
        });
        return [report, ...(output.length
            ? output
            : [new MainframeItem('No output yet: open the job report')])];
    };
    const item = new MainframeItem(
        `${job.jobname ?? 'Job'}(${job.jobid ?? job.id}) - ${job.status.toUpperCase()}`,
        job.status === 'failed' ? 'error' : 'folder', children);
    item.description =
        [job.retcode, job.parity?.verdict].filter(Boolean).join(', ');
    return item;
}

/** The rows, or a line that says why there are none, or that some are missing. */
function listing(
    items: vscode.TreeItem[],
    truncated: boolean,
    empty: string
): vscode.TreeItem[] {
    if (truncated) {
        return [...items,
            new MainframeItem('List cut off, there may be more', 'info')];
    }
    return items.length ? items : [new MainframeItem(empty)];
}

/** A dataset with no members: it says why instead of opening. */
function flatRow(
    name: string, item: Parameters<typeof explainNotPartitioned>[1]
): vscode.TreeItem {
    const row = new MainframeItem(name, 'file-binary');
    const message = explainNotPartitioned(name, item);
    if (item.organization === 'sequential') {
        row.contextValue = 'verishift.sequentialDataset';
    }
    row.description = [item.dsorg, item.recfm, item.lrecl].filter(Boolean).join(' ');
    row.tooltip = message;
    row.command = {
        command: 'verishift.explainDataset',
        title: 'Why This Cannot Be Opened',
        arguments: [message]
    };
    return row;
}

function warning(label: string, tooltip: string): MainframeItem {
    const item = new MainframeItem(label, 'warning');
    item.tooltip = tooltip;
    return item;
}
