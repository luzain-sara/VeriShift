import type { TestCase } from "../api/types";

/** Invented for the demo form. Not taken from any evaluation file. */
export const SAMPLE_RECORDS = ["DEMO1|1234.50|3.25|5", "DEMO2|880.00|12.00|30", "DEMO3|64000.00|9.75|45"];
export const SAMPLE_DESCRIPTION = "Sample data";

const FIELDS = 4; // ID|BALANCE|RATE|DAYS
const MAX_LINE = 120; // the COBOL program's input line width

/** One loan record per line -> one test case each, with the END line the program waits for. */
export function parseRecords(text: string): { cases: TestCase[]; errors: string[] } {
  const cases: TestCase[] = [], errors: string[] = [];
  text.split(/\r\n?|\n/).forEach((raw, i) => {
    const line = raw.trim();
    if (!line || line === "END") return;
    if (line.split("|").length !== FIELDS) errors.push(`Line ${i + 1}: expected ID|BALANCE|RATE|DAYS`);
    else if (line.length > MAX_LINE) errors.push(`Line ${i + 1}: longer than ${MAX_LINE} characters`);
    else cases.push({
      id: `TC${cases.length + 1}`, stdin: `${line}\nEND\n`, origin: "manual",
      ...(SAMPLE_RECORDS.includes(line) ? { description: SAMPLE_DESCRIPTION } : {}),
    });
  });
  return { cases, errors };
}

/** The reverse, for copying a run. Cases that are not a single record cannot be shown in the form. */
export function toRecords(cases: TestCase[]): { text: string; skipped: number } {
  const lines = cases.flatMap((c) => {
    const m = /^([^\n]+)\nEND\n?$/.exec(c.stdin ?? "");
    return m && !Object.keys(c.files ?? {}).length ? [m[1]] : [];
  });
  return { text: lines.join("\n"), skipped: cases.length - lines.length };
}
