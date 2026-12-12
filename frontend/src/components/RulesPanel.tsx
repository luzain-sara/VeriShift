import type { BusinessRule } from "../api/types";

/** Two formats exist. Pipeline rules (they carry `condition`) list individual lines; the documented
 *  hand-written format is [start, end]. */
export function ruleLines(r: BusinessRule): string {
  const lines = Array.isArray(r.cobol_lines) ? r.cobol_lines : [];
  if (lines.length === 0) return "—";
  if (lines.length === 2 && !("condition" in r)) return lines[0] === lines[1] ? `${lines[0]}` : `${lines[0]}–${lines[1]}`;
  const groups: [number, number][] = [];
  for (const n of lines) {
    const last = groups[groups.length - 1];
    if (last && n === last[1] + 1) last[1] = n;
    else groups.push([n, n]);
  }
  return groups.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
}

export function RulesPanel({ rules }: { rules: BusinessRule[] | null }) {
  if (!rules || rules.length === 0)
    return <p className="muted">No business rules yet. They appear after the COBOL has been translated.</p>;
  return (
    <table className="tbl">
      <thead><tr><th>ID</th><th>Rule</th><th>COBOL lines</th></tr></thead>
      <tbody>
        {rules.map((r) => (
          <tr key={r.id}>
            <td>{r.id}</td><td>{r.description}</td>
            <td>{ruleLines(r)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
