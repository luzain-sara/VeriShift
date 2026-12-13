import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import type { TestCase } from "../api/types";
import { CodeEditor } from "./CodeEditor";

export type ResourceContent =
  | { kind: "code"; title: string; language: "cobol" | "python"; text: string; filename: string; note?: string }
  | { kind: "tests"; title: string; cases: TestCase[]; note?: string }
  | { kind: "json"; title: string; value: unknown; note?: string; href?: string };

/** Right-hand drawer that shows the content of whichever run resource was selected in the sidebar. */
export function ResourceViewer({ content, onClose }: { content: ResourceContent; onClose: () => void }) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    closeRef.current?.focus();
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <>
      <div className="scrim" onClick={onClose} />
      <aside className="drawer right" role="dialog" aria-modal="true" aria-label={content.title}>
        <header><h2>{content.title}</h2>
          <button ref={closeRef} type="button" className="iconbtn" aria-label="Close resource" onClick={onClose}><X size={18} /></button></header>
        <div className="body" style={{ padding: 16 }}>
          {content.note && <p className="notice" style={{ marginBottom: 12 }}>{content.note}</p>}
          {content.kind === "code" && (
            <CodeEditor label={content.title} language={content.language} value={content.text} readOnly height="70vh" filename={content.filename} />
          )}
          {content.kind === "tests" && (content.cases.length === 0
            ? <div className="empty"><b>No test cases</b></div>
            : (
              <table className="tbl" aria-label={content.title}>
                <thead><tr><th>ID</th><th>Origin</th><th>Rules</th><th>stdin</th></tr></thead>
                <tbody>{content.cases.map((c) => (
                  <tr key={c.id}><td className="num">{c.id}</td><td>{c.origin ?? "—"}</td>
                    <td>{c.rule_ids?.join(", ") || "—"}</td><td><pre>{c.stdin}</pre></td></tr>))}</tbody>
              </table>))}
          {content.kind === "json" && (
            <>
              <pre className="preview" aria-label={`${content.title} content`}>{JSON.stringify(content.value, null, 2)}</pre>
              {content.href && <p style={{ marginTop: 10 }}><a className="btn" href={content.href} download>Download full run record (JSON)</a></p>}
            </>
          )}
        </div>
      </aside>
    </>
  );
}
