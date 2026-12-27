import assert from 'node:assert/strict';
import { test } from 'node:test';
import { restoreEdits } from '../services/editSessions';

test('only edits whose document is still open are restored', () => {
    const session = { runId: 1, base: 'x', backend: 'http://mock.invalid' };
    const restored = restoreEdits(
        [['untitled:Untitled-1', session], ['untitled:Untitled-2', session]],
        new Set(['untitled:Untitled-2']));

    assert.deepEqual([...restored.keys()], ['untitled:Untitled-2']);
});
