// The command around the job graph, with a fake window.
import { commandFor, script } from './fakeVscode';
import assert from 'node:assert/strict';
import * as path from 'node:path';
import { test } from 'node:test';
import { CommandContext } from '../commands/context';
import { registerJobs } from '../commands/jobs';

const vscode = require('vscode');

test('two job graph tabs cannot run at the same time', async () => {
    const sample = path.join(__dirname, '..', '..', 'samples', 'bank-batch');
    const tabs: ((message: unknown) => Promise<void>)[] = [];
    const messages = script([]);
    let asked = 0;
    vscode.ViewColumn = { One: 1, Two: 2 };
    vscode.window.showQuickPick = async (items: any[]) => items[0];
    vscode.window.showOpenDialog = async () => [{ fsPath: sample }];
    vscode.window.createOutputChannel = () => ({ appendLine() {}, show() {} });
    vscode.window.createWebviewPanel = () => ({
        webview: {
            onDidReceiveMessage: (handler: any) => { tabs.push(handler); }
        }
    });
    // The confirmation stays open, so the first request is still busy.
    vscode.window.showWarningMessage = () => {
        asked += 1;
        return new Promise(() => {});
    };
    registerJobs(new CommandContext(
        { baseUrl: 'http://mock.invalid' } as any, {} as any, {} as any, {} as any));

    await commandFor('verishift.discoverJobs')();
    await commandFor('verishift.discoverJobs')();
    void tabs[0]({ action: 'run' });
    await tabs[1]({ action: 'run' });

    assert.equal(asked, 1);
    assert.match(messages.join(), /still working/);
});
