/* Pure derivations from the candidate and the test suite. */
import { GENERATED, MUTANTS, PROFILES, RULES, SUITE, type Case } from "../data/sample";
import { behaviourKey, fingerprint, runRecord } from "../engine/sim";

export const PY_PATH = "modernized/loan_processing.py";
export const COB_PATH = "original/cbl/loan_processing.cob";

export interface CaseResult extends Case { cobol: string; python: string; pass: boolean }
export interface MutantResult { id: string; operator: string; rule: string; from: string; to: string; line: number; killedBy: string[] }
export interface Record_ {
  verification?: { suite: number; results: CaseResult[] };
  mutation?: { suite: number; mutants: MutantResult[] };
}
export type Evidence = Record<string, Record_>;

export const suiteFor = (withGenerated: boolean): Case[] => (withGenerated ? [...SUITE, ...GENERATED] : SUITE);

export const lineOf = (src: string, needle: string) => src.slice(0, Math.max(0, src.indexOf(needle))).split("\n").length;

export function profileOf(py: string) { return PROFILES[behaviourKey(py)] ?? null; }

export function verifyCandidate(py: string, withGenerated: boolean): CaseResult[] | null {
  const profile = profileOf(py);
  if (!profile) return null;
  return suiteFor(withGenerated).map((t) => {
    const cobol = runRecord(t.record, { truncate: true });
    const python = runRecord(t.record, profile);
    return { ...t, cobol, python, pass: cobol === python };
  });
}

export function mutateCandidate(py: string, withGenerated: boolean): MutantResult[] | null {
  const profile = profileOf(py);
  const base = verifyCandidate(py, withGenerated);
  if (!profile || !base) return null;
  return MUTANTS.map((m) => ({
    id: m.id, operator: m.operator, rule: m.rule, from: m.from, to: m.to,
    line: lineOf(py, m.find),
    killedBy: base.filter((t) => t.pass && runRecord(t.record, { ...profile, ...m.apply }) !== t.python).map((t) => t.id),
  }));
}

/** Python line range for a rule: from its "# R-00x" marker to the next blank line. */
export function pyRange(py: string, ruleId: string): [number, number] | null {
  const lines = py.split("\n");
  const start = lines.findIndex((l) => l.includes(`# ${ruleId}`));
  if (start < 0) return null;
  let end = start + 1;
  while (end < lines.length - 1 && lines[end + 1].trim() && !lines[end + 1].includes("# R-")) end++;
  return [start + 1, end + 1];
}

export type Freshness = "none" | "current" | "stale";

export function freshness(evidence: Evidence, py: string, kind: "verification" | "mutation", withGenerated: boolean): Freshness {
  const mine = evidence[fingerprint(py)]?.[kind];
  if (mine && mine.suite === suiteFor(withGenerated).length) return "current";
  return Object.values(evidence).some((r) => r[kind]) ? "stale" : "none";
}

export const ruleById = (id: string) => RULES.find((r) => r.id === id)!;

/** Why a mismatch matters, keyed by case. */
export const EXPLAIN: Record<string, { title: string; why: string; rule: string; cobolLine: number; pyNeedle: string }> = {
  "H-001": { title: "Rate keeps a third decimal", why: "WS-INTEREST-RATE is PIC S9(3)V99 and its COMPUTE is not ROUNDED, so COBOL stores 5.255 as 5.25. The candidate keeps 5.255 and charges more interest.", rule: "R-003", cobolLine: 84, pyNeedle: "rate = Decimal(" },
  "H-002": { title: "Fractional days are rejected", why: "WS-DAYS-OVERDUE is PIC S9(4), so COBOL truncates 10.5 to 10 and accepts the record. The candidate rejects it.", rule: "R-002", cobolLine: 87, pyNeedle: "days != days.to_integral_value()" },
};
