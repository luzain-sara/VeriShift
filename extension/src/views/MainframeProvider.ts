import * as vscode from 'vscode';
import { ProjectsApi } from '../api/projects';
import { DeploymentsApi } from '../api/deployments';
import { ApiError, errorMessage, errorTitle } from '../api/request';
import { UssEntry } from '../models/project';

type Folding = 'leaf' | 'folder';

export class MainframeItem extends vscode.TreeItem {
    constructor(
        label: string,
        folding: Folding,
        icon?: string,
        /** Loads the rows under this one. */
        readonly load?: () => Promise<vscode.TreeItem[]>
    ) {
        super(label, folding === 'folder'
            ? vscode.TreeItemCollapsibleState.Collapsed
            : vscode.TreeItemCollapsibleState.None);
        if (icon) {
            this.iconPath = new vscode.ThemeIcon(icon);
        }
    }
}

/**
 * What the backend can reach on the mainframe, and the jobs it submitted.
 * Everything goes through the backend: the extension holds no credentials.
 */
export class MainframeProvider
    implements vscode.TreeDataProvider<vscode.TreeItem> {

    private readonly changed = new vscode.EventEmitter<void>();
    readonly onDidChangeTreeData = this.changed.event;

    /** Set only by a sign-in test that succeeded. */
    private signedIn?: { host: string; at: string };

    constructor(
        private readonly api: ProjectsApi,
        private readonly deployments?: DeploymentsApi
    ) {}

    changedJobs(): void {
        this.changed.fire();
    }

    getTreeItem(element: vscode.TreeItem): vscode.TreeItem {
        return element;
    }

    refresh(): void {
        this.signedIn = undefined;
        this.changed.fire();
    }

    showSignedIn(host: string): void {
        this.signedIn = { host, at: new Date().toLocaleTimeString() };
        this.changed.fire();
    }

    async getChildren(element?: vscode.TreeItem): Promise<vscode.TreeItem[]> {
        try {
            if (!element) {
                return await this.roots();
            }
            return element instanceof MainframeItem && element.load
                ? await element.load()
                : [];
        } catch (error) {
            return [warning(errorTitle(error), errorMessage(error))];
        }
    }

    private async roots(): Promise<vscode.TreeItem[]> {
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

        const connection = new MainframeItem(
            status.host ?? 'mainframe', 'leaf',
            this.signedIn ? 'pass' : 'plug');
        connection.description = this.signedIn
            ? `signed in at ${this.signedIn.at}`
            : 'configured, not tested';
        connection.tooltip = this.signedIn
            ? `The backend signed in to ${this.signedIn.host}.`
            : 'The backend has a profile but has not signed in yet. ' +
              'Click to test the connection.';
        connection.command = {
            command: 'verishift.testMainframe',
            title: 'Test Mainframe Connection'
        };

        const jobs = new MainframeItem('Jobs', 'folder', 'server-process',
            () => this.jobs());
        jobs.contextValue = 'verishift.jobs';

        return [
            connection,
            new MainframeItem('Datasets', 'folder', 'database',
                () => this.datasets()),
            new MainframeItem('USS files', 'folder', 'folder-library',
                () => this.ussRoot()),
            ...(this.deployments ? [jobs] : [])
        ];
    }

    private async datasets(): Promise<vscode.TreeItem[]> {
        const { names, truncated } = await this.api.datasets();
        return listing(names.map((name) => new MainframeItem(
            name, 'folder', 'library', () => this.members(name))),
            truncated, 'No allowed datasets are visible');
    }

    private async members(dataset: string): Promise<vscode.TreeItem[]> {
        const { names, truncated } = await this.api.members(dataset);
        return listing(
            names.map((name) => new MainframeItem(name, 'leaf', 'file-code')),
            truncated, 'No members');
    }

    private async jobs(): Promise<vscode.TreeItem[]> {
        let jobs;
        try {
            jobs = await this.deployments!.jobs();
        } catch (error) {
            if (error instanceof ApiError && error.status === 404) {
                return [warning('Jobs not available',
                    'This backend version has no job routes.')];
            }
            throw error;
        }
        return listing(jobs.map((job) => {
            const item = new MainframeItem(
                `${job.jobname ?? 'Job'} ${job.jobid ?? job.id}`, 'leaf',
                job.status === 'failed' ? 'error' : 'output');
            item.description = [job.status, job.retcode, job.parity?.verdict]
                .filter(Boolean).join(', ');
            item.command = {
                command: 'verishift.showJob',
                title: 'Show Job',
                arguments: [job.id]
            };
            return item;
        }), false, 'No jobs submitted yet');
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
            const why = capabilities.problem ??
                'No USS folder is configured on the Zowe adapter.';
            return [warning('USS browsing not available', why)];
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
            ? new MainframeItem(entry.name, 'folder', 'folder',
                () => this.folder(path))
            : new MainframeItem(entry.name, 'leaf', 'file');
        item.tooltip = path;
        if (!directory) {
            item.description = `${entry.size} bytes`;
        }
        return item;
    }
}

/** The rows, or a line that says why there are none, or that some are missing. */
function listing(
    items: vscode.TreeItem[],
    truncated: boolean,
    empty: string
): vscode.TreeItem[] {
    if (truncated) {
        return [...items, new MainframeItem(
            'List cut off, there may be more', 'leaf', 'info')];
    }
    return items.length ? items : [new MainframeItem(empty, 'leaf')];
}

function warning(label: string, tooltip: string): MainframeItem {
    const item = new MainframeItem(label, 'leaf', 'warning');
    item.tooltip = tooltip;
    return item;
}
