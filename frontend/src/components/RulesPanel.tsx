import type { BusinessRule } from "../api/types";

export function RulesPanel({ rules }: { rules: BusinessRule[] | null }) {
  if (!rules || rules.length === 0)
    return <p className="muted">No business rules yet. Extraction is provided by the intelligence pipeline.</p>;
  return (
    <table className="tbl">
      <thead><tr><th>ID</th><th>Rule</th><th>COBOL lines</th></tr></thead>
      <tbody>
        {rules.map((r) => (
          <tr key={r.id}>
            <td>{r.id}</td><td>{r.description}</td>
            <td>{Array.isArray(r.cobol_lines) && r.cobol_lines.length ? `${r.cobol_lines[0]}–${r.cobol_lines[r.cobol_lines.length - 1]}` : "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
