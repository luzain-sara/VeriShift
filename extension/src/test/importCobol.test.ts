import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import * as path from 'node:path';
import { test } from 'node:test';
import { inspectProgram, saveImport } from '../services/importCobol';

const PROGRAM = [
    '       IDENTIFICATION DIVISION.',
    '       PROGRAM-ID. MOCKINT.',
    '       DATA DIVISION.',
    '       WORKING-STORAGE SECTION.',
    '       COPY RATES.',
    '       PROCEDURE DIVISION.',
    '           STOP RUN.', ''
].join('\n');

function incoming() {
    const folder = mkdtempSync(path.join(tmpdir(), 'verishift-'));
    const source = path.join(folder, 'mockint.cbl');
    writeFileSync(source, PROGRAM);
    return { folder, source };
}

test('a new program is described, with what is missing', () => {
    const plan = inspectProgram(incoming().source);
    assert.equal(plan.program, 'MOCKINT');
    assert.equal(plan.format, 'fixed');
    assert.equal(plan.lines, 7);
    assert.deepEqual(plan.missing, ['RATES']);
});

test('importing copies everything and never overwrites', async () => {
    const { folder, source } = incoming();
    mkdirSync(path.join(folder, 'other'));
    const picked = path.join(folder, 'other', 'rates-v2.txt');
    writeFileSync(picked, '       01 RATE PIC 9.\n');
    const chosen = new Map([['RATES', picked]]);
    const workspace = mkdtempSync(path.join(tmpdir(), 'verishift-'));
    const plan = inspectProgram(source, chosen);

    const first = await saveImport(plan, workspace, chosen);
    const second = await saveImport(plan, workspace, chosen);

    assert.deepEqual(plan.missing, []);
    assert.match(second.folder, /MOCKINT-2$/);
    assert.equal(readFileSync(first.source, 'utf8'), PROGRAM);
    assert.equal(readFileSync(source, 'utf8'), PROGRAM);
    assert.match(readFileSync(
        path.join(first.folder, 'source', 'RATES.cpy'), 'utf8'), /RATE PIC/);
});

test('files that are not COBOL text are refused', () => {
    const { folder } = incoming();
    const file = (name: string, data: string | Uint8Array) => {
        const target = path.join(folder, name);
        writeFileSync(target, data);
        return target;
    };
    assert.throws(() => inspectProgram(file('a.cbl', '')), /empty/);
    assert.throws(() => inspectProgram(file('b.cbl', 'MOCK notes')), /COBOL/);
    assert.throws(() => inspectProgram(
        file('c.cbl', new Uint8Array([0xc9, 0xc4, 0x40]))), /UTF-8/);
});
