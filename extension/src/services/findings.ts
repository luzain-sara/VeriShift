// Says in plain words why a test case did not pass. No 'vscode' import.
import { CaseComparison, ExecutionSide, TestCase } from '../models/run';

export interface Finding {
    testCaseId: string;
    problems: string[];
}

const SIDES = [['COBOL', 'cobol'], ['Python', 'python']] as const;

/** Declared output files that a program which finished did not write. */
export function missingOutputs(
    item: CaseComparison,
    testCase: TestCase | undefined
): { file: string; side: string }[] {
    const declared = (testCase?.output_files ?? [])
        // Results are keyed by the file name, as in the backend.
        .map((path) => path.split('/').pop() ?? path);

    return declared.flatMap((file) => SIDES
        .filter(([, key]) => {
            const result: ExecutionSide | undefined = item[key];
            return result?.status === 'ok' && !result.truncated &&
                result.output_files !== undefined &&
                !(file in result.output_files);
        })
        .map(([side]) => ({ file, side })));
}

export function caseProblems(
    item: CaseComparison,
    testCase: TestCase | undefined
): string[] {
    const problems: string[] = [];

    for (const [side, key] of SIDES) {
        const result: ExecutionSide | undefined = item[key];
        const exit = result?.exit_code ?? 'none';
        switch (result?.status) {
            case 'timeout':
                problems.push(`${side} timed out.`);
                break;
            case 'infra_error':
                problems.push(
                    `Infrastructure error: ${side} could not be run.`);
                break;
            case 'compile_error':
                problems.push(`${side} did not compile.`);
                break;
            case 'runtime_error':
                problems.push(`${side} ended with an error (exit code ${exit}).`);
                break;
        }
        if (result?.truncated) {
            problems.push(`${side} output was too long and was cut off.`);
        }
        const undecoded = Object.keys(result?.undecoded_sha256 ?? {});
        if (undecoded.length) {
            problems.push(
                `${side} output is not valid text in: ${undecoded.join(', ')}. ` +
                'The shown text is only an approximation.');
        }
    }

    for (const { file, side } of missingOutputs(item, testCase)) {
        problems.push(`${side} did not write the required file ${file}.`);
    }

    if (item.verdict === 'mismatch') {
        const channels = [...new Set(item.diffs.map((diff) => diff.channel))];
        problems.push(`Behaviour differs in: ${channels.join(', ')}.`);
    }
    if (item.verdict !== 'match' && problems.length === 0) {
        problems.push(`Not compared: ${item.verdict.replace(/_/g, ' ')}.`);
    }
    return problems;
}

export function findings(
    cases: CaseComparison[],
    testCases: TestCase[] | null | undefined
): Finding[] {
    const byId = new Map((testCases ?? []).map((item) => [item.id, item]));
    return cases
        .map((item) => ({
            testCaseId: item.test_case_id,
            problems: caseProblems(item, byId.get(item.test_case_id))
        }))
        .filter((finding) => finding.problems.length > 0);
}
