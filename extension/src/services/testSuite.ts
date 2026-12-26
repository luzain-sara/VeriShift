import { TestCase } from '../models/run';

/**
 * Reads a test suite file: a JSON list of test cases, as Studio uses.
 * The backend validates the details; this only catches the wrong kind of file.
 */
export function parseTestSuite(text: string): TestCase[] {
    let data: unknown;
    try {
        data = JSON.parse(text.replace(/^\uFEFF/, ''));
    } catch {
        throw new Error('The test suite file is not valid JSON.');
    }

    if (!Array.isArray(data) || data.length === 0) {
        throw new Error(
            'The test suite must be a JSON list with at least one test case.'
        );
    }
    data.forEach((item: unknown, index) => {
        const id = (item as { id?: unknown } | null)?.id;
        if (typeof id !== 'string' || !id) {
            throw new Error(`Test case ${index + 1} has no "id".`);
        }
    });
    return data as TestCase[];
}
