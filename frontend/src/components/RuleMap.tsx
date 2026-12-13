import { CheckCircle2, MinusCircle } from "lucide-react";
import { formatLines, type RuleMapping } from "../lib/evidence";

/** Rule selector above the editors. A mapped rule highlights its COBOL and Python lines; an unmapped one says so. */
export function RuleChips({ mappings, selected, onSelect }: {
  mappings: RuleMapping[]; selected: string | null; onSelect: (id: string | null) => void;
}) {
  if (mappings.length === 0) return <p className="muted small" style={{ marginBottom: 10 }}>No business rules yet. They appear after the COBOL has been translated.</p>;
  const sel = mappings.find((m) => m.rule.id === selected) ?? null;
  return (
    <div style={{ marginBottom: 12 }}>
      <div className="rulebar" role="group" aria-label="business rules">
        <span className="mono-label">Rules</span>
        {mappings.map((m) => (
          <button key={m.rule.id} type="button" className={`chip${m.mapped ? "" : " unmapped"}`} aria-pressed={selected === m.rule.id}
                  title={m.mapped ? undefined : "No Python mapping for this rule"} onClick={() => onSelect(selected === m.rule.id ? null : m.rule.id)}>
            {m.rule.id}{!m.mapped && <span className="sr-only"> (unmapped)</span>}
          </button>
        ))}
      </div>
      {sel && (
        <p className="ruleinfo" aria-live="polite">
          <b>{sel.rule.id}</b> {sel.rule.description}{" "}
          <span className="muted">COBOL {sel.cobolLines.length ? formatLines(sel.cobolLines) : "—"} ·{" "}
            {sel.mapped ? `Python ${formatLines(sel.pythonLines)}` : <b>No Python mapping available for this rule.</b>}</span>
        </p>
      )}
    </div>
  );
}

/** Business Rule Mapping list used on the evidence page. */
export function RuleMapList({ mappings, selected, onSelect }: {
  mappings: RuleMapping[]; selected: string | null; onSelect: (id: string | null) => void;
}) {
  const mapped = mappings.filter((m) => m.mapped).length;
  return (
    <section className="rulemap" aria-label="business rule mapping">
      <header><span>Business Rule Mapping</span><span className="pill">{mapped} / {mappings.length}</span></header>
      {mappings.length === 0 ? <p className="muted small" style={{ padding: 12 }}>No business rules were extracted for this run.</p> : (
        <ul>
          {mappings.map((m) => (
            <li key={m.rule.id} className={m.mapped ? "ok" : "un"}>
              <button type="button" aria-pressed={selected === m.rule.id} onClick={() => onSelect(selected === m.rule.id ? null : m.rule.id)}>
                {m.mapped ? <CheckCircle2 size={16} aria-label="mapped" /> : <MinusCircle size={16} aria-label="unmapped" />}
                <span className="rid">{m.rule.id}</span>
                <span className="rule-copy"><span className="rule-description" title={m.rule.description}>{m.rule.description}</span>
                  <span className="lines">{m.mapped ? `COBOL ${formatLines(m.cobolLines) || "—"} → Python ${formatLines(m.pythonLines)}` : "No Python mapping"}</span></span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
