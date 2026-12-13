import cobol from "../samples/loan_processing.cbl?raw";
import suite from "../samples/loan_processing_initial_suite.json";
import type { TestCase } from "../api/types";

/** The loan-processing example shipped with the project: the COBOL source and the approved 10-case
 *  initial suite, with its case IDs, origins and rule associations unchanged. */
export const EXAMPLE = {
  name: "Loan Processing Modernization",
  filename: "loan_processing.cbl",
  cobol: cobol as string,
  cases: suite as unknown as TestCase[],
};

/** One record per line, the way the form's records box shows them. */
export const exampleRecords = (): string =>
  EXAMPLE.cases.map((c) => (c.stdin ?? "").replace(/\nEND\n?$/, "")).join("\n");

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  return n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`;
}
