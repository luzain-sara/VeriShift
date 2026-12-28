// These compile and run real programs when GnuCOBOL is installed.
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import * as path from 'node:path';
import { test } from 'node:test';
import {
    cobcVersion,
    cobolEnv,
    compileCobol,
    findCobc,
    findCopybooks,
    parseDiagnostics,
    startProgram
} from '../services/localCobol';

const cobc = findCobc('');
const real = { skip: cobc ? false : 'GnuCOBOL is not installed' };

const program = (...procedure: string[]) => [
    '       IDENTIFICATION DIVISION.',
    '       PROGRAM-ID. FEE.',
    '       DATA DIVISION.',
    '       WORKING-STORAGE SECTION.',
    '       01 LATE-DAYS PIC 9(3).',
    '       PROCEDURE DIVISION.',
    ...procedure.map((line) => `           ${line}`), ''
].join('\n');

const FEE = program(
    'ACCEPT LATE-DAYS',
    'EVALUATE TRUE',
    '    WHEN LATE-DAYS <= 5 DISPLAY 0',
    '    WHEN LATE-DAYS <= 15 DISPLAY 250',
    '    WHEN OTHER DISPLAY 1000',
    'END-EVALUATE',
    'STOP RUN.');

async function build(source: string) {
    const folder = mkdtempSync(path.join(tmpdir(), 'verishift-'));
    const file = path.join(folder, 'FEE.CBL');
    writeFileSync(file, source);
    const executable = path.join(folder,
        process.platform === 'win32' ? 'fee.exe' : 'fee');
    return {
        executable,
        result: await compileCobol(cobc!, file, executable, [])
    };
}

const run = async (executable: string, input: string, timeout = 10_000) => {
    const running = startProgram(executable, cobolEnv(cobc!), timeout);
    running.write(input);
    return running.done;
};

test('a compiler that is not there is not found', () => {
    assert.equal(findCobc(path.join(tmpdir(), 'no-such-cobc')), undefined);
    assert.equal(findCobc('cobc'), undefined);
    assert.equal(findCobc('', { PATH: '.' }), undefined);
});

test('compiler messages become file, line and severity', () => {
    assert.deepEqual(
        parseDiagnostics('C:\\a\\FEE.CBL:7: error: MOCK is not defined'),
        [{ file: 'C:\\a\\FEE.CBL', line: 7, severity: 'error',
            message: 'MOCK is not defined' }]);
});

test('missing copybooks are named, nested ones are followed', () => {
    const folder = mkdtempSync(path.join(tmpdir(), 'verishift-'));
    const file = path.join(folder, 'P.CBL');
    writeFileSync(file, '       COPY LIMITS.\n');
    writeFileSync(path.join(folder, 'LIMITS.cpy'), '       COPY ABSENT.\n');
    const found = findCopybooks(file, [folder]);
    assert.equal(found.files.length, 1);
    assert.deepEqual(found.missing, ['ABSENT']);
});

test('the fee program compiles and gives the expected fees', real, async () => {
    assert.match(await cobcVersion(cobc!), /GnuCOBOL/);
    const { executable, result } = await build(FEE);
    assert.ok(result.ok, result.messages);
    const fees = [[0, 0], [3, 0], [5, 0], [6, 250], [10, 250], [15, 250],
        [16, 1000], [30, 1000]];
    for (const [days, fee] of fees) {
        const outcome = await run(executable, `${days}\n`);
        assert.equal(outcome.status, 'finished', outcome.stderr);
        assert.equal(Number(outcome.stdout.trim()), fee, `${days} days`);
    }
});

test('invalid source fails with the line of the error', real, async () => {
    const { result } = await build(program('MOVE 1 TO NOWHERE.'));
    assert.equal(result.ok, false);
    assert.equal(parseDiagnostics(result.messages)
        .find((item) => item.severity === 'error')?.line, 7);
});

test('a waiting program times out, or can be cancelled', real, async () => {
    const { executable } = await build(FEE);
    const late = startProgram(executable, cobolEnv(cobc!), 200);
    assert.equal((await late.done).status, 'timed out');
    const stopped = startProgram(executable, cobolEnv(cobc!), 10_000);
    stopped.cancel();
    assert.equal((await stopped.done).status, 'cancelled');
});
