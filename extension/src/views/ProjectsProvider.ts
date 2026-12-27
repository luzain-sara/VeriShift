import * as vscode from 'vscode';
import { ProjectsApi } from '../api/projects';
import { errorMessage, errorTitle } from '../api/request';
import { Project, ProjectFile } from '../models/project';

export class ProjectItem extends vscode.TreeItem {
    constructor(readonly project: Project) {
        super(project.name, vscode.TreeItemCollapsibleState.Collapsed);
        this.id = `project-${project.id}`;
        this.contextValue = 'verishift.project';
        this.iconPath = new vscode.ThemeIcon('project');
    }
}

export class ProjectFileItem extends vscode.TreeItem {
    constructor(
        readonly projectId: number,
        readonly snapshotId: number,
        readonly file: ProjectFile
    ) {
        super(file.path, vscode.TreeItemCollapsibleState.None);
        this.contextValue = `verishift.${file.kind}`;
        this.description = file.kind;
        this.iconPath = new vscode.ThemeIcon(
            file.kind === 'program' ? 'file-code' : 'file');
        this.command = {
            command: 'verishift.openProjectFile',
            title: 'Open',
            arguments: [this]
        };
    }
}

export class ProjectsProvider
    implements vscode.TreeDataProvider<vscode.TreeItem> {

    private readonly changed = new vscode.EventEmitter<void>();
    readonly onDidChangeTreeData = this.changed.event;

    constructor(private readonly api: ProjectsApi) {}

    getTreeItem(element: vscode.TreeItem): vscode.TreeItem {
        return element;
    }

    refresh(): void {
        this.changed.fire();
    }

    async getChildren(element?: vscode.TreeItem): Promise<vscode.TreeItem[]> {
        try {
            if (!element) {
                const projects = await this.api.list();
                return projects.length
                    ? projects.map((project) => new ProjectItem(project))
                    : [note('No projects yet', 'Use + to create one.')];
            }
            if (element instanceof ProjectItem) {
                return await this.files(element.project.id);
            }
            return [];
        } catch (error) {
            const item = note(errorTitle(error), errorMessage(error));
            item.iconPath = new vscode.ThemeIcon('warning');
            return [item];
        }
    }

    /** The files of the newest snapshot. */
    private async files(projectId: number): Promise<vscode.TreeItem[]> {
        const { snapshots } = await this.api.get(projectId);
        const latest = snapshots.reduce(
            (newest, item) => Math.max(newest, item.id), 0);
        if (!latest) {
            return [note('No files yet', 'Right-click the project to upload.')];
        }
        const files = await this.api.files(projectId, latest);
        return files.map(
            (file) => new ProjectFileItem(projectId, latest, file));
    }
}

function note(label: string, tooltip: string): vscode.TreeItem {
    const item = new vscode.TreeItem(
        label, vscode.TreeItemCollapsibleState.None);
    item.tooltip = tooltip;
    return item;
}
