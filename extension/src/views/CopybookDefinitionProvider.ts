import * as vscode from 'vscode';
import { ProjectsApi } from '../api/projects';
import { copyTarget, datasetKind } from '../services/copybooks';

/** "Go to Definition" (F12) on a COPY line opens the copybook. */
export class CopybookDefinitionProvider implements vscode.DefinitionProvider {
    constructor(private readonly api: ProjectsApi) {}

    async provideDefinition(
        document: vscode.TextDocument,
        position: vscode.Position
    ): Promise<vscode.Location | undefined> {
        const name = copyTarget(document.lineAt(position.line).text);
        if (!name) {
            return undefined;
        }
        const target = document.uri.scheme === 'verishift'
            ? await this.onMainframe(name.toUpperCase())
            : (await vscode.workspace.findFiles(
                `**/{${name},${name.toUpperCase()}}.{cpy,copy,CPY,COPY}`,
                '**/node_modules/**', 1))[0];
        return target &&
            new vscode.Location(target, new vscode.Position(0, 0));
    }

    /** The first allowed copybook dataset that has the member. */
    private async onMainframe(name: string): Promise<vscode.Uri | undefined> {
        const { names } = await this.api.datasets();
        for (const dataset of names.filter(
            (item) => datasetKind(item) === 'copybook')) {
            if ((await this.api.members(dataset)).names.includes(name)) {
                return vscode.Uri.from({
                    scheme: 'verishift',
                    path: `/member/${dataset}/${name}.cpy`
                });
            }
        }
        return undefined;
    }
}
