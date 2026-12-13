import { useEffect, useRef, useState } from "react";
import Editor from "@monaco-editor/react";
import { Check, Copy, Maximize2, Minimize2 } from "lucide-react";

interface Props {
  language: "cobol" | "python";
  value: string;
  onChange?: (v: string) => void;
  readOnly?: boolean;
  height?: string;
  label: string;
  /** File name shown in the header, e.g. loan_processing.cbl. */
  filename?: string;
  /** 1-based line numbers to highlight. The first one is scrolled into view. */
  highlight?: number[];
  /** Shown instead of the editor when there is no content yet. */
  emptyTitle?: string;
  emptyText?: string;
}

export const toLF = (s: string) => s.replace(/\r\n?/g, "\n");

type Ed = {
  getModel(): { setEOL(n: number): void } | null;
  createDecorationsCollection(d: unknown[]): { set(d: unknown[]): void; clear(): void };
  revealLineInCenterIfOutsideViewport(n: number): void;
  layout(): void;
};

export function CodeEditor({ language, value, onChange, readOnly, height = "360px", label, filename, highlight, emptyTitle, emptyText }: Props) {
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState(false);
  const [ready, setReady] = useState(0);
  const ed = useRef<Ed | null>(null);
  const deco = useRef<{ set(d: unknown[]): void; clear(): void } | null>(null);

  useEffect(() => {
    const e = ed.current;
    if (!e) return;
    deco.current?.clear();
    const lines = highlight ?? [];
    deco.current = e.createDecorationsCollection(lines.map((n) => ({
      range: { startLineNumber: n, startColumn: 1, endLineNumber: n, endColumn: 1 },
      options: { isWholeLine: true, className: "hl-line", linesDecorationsClassName: "hl-glyph" },
    })));
    if (lines.length) e.revealLineInCenterIfOutsideViewport(lines[0]);
  }, [highlight, value, ready]);

  useEffect(() => { requestAnimationFrame(() => ed.current?.layout()); }, [expanded]);
  useEffect(() => {
    if (!expanded) return;
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setExpanded(false); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [expanded]);

  async function copy() {
    try { await navigator.clipboard.writeText(value); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { /* clipboard blocked */ }
  }

  const tag = language === "cobol" ? "C" : "Py";
  return (
    <div className={`editor${expanded ? " expanded" : ""}`} aria-label={label} role="group">
      <div className="editor-bar">
        <span className={`lang ${language}`} aria-hidden="true">{tag}</span>
        <span className="fname" title={filename}>{filename ?? label}</span>
        {readOnly && <span className="mono-label">read-only</span>}
        <button type="button" className="iconbtn" onClick={copy} aria-label={`Copy ${label}`} disabled={!value}>
          {copied ? <Check size={15} /> : <Copy size={15} />}
        </button>
        <button type="button" className="iconbtn" onClick={() => setExpanded((x) => !x)}
                aria-label={expanded ? `Collapse ${label}` : `Expand ${label}`}>
          {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
        </button>
      </div>
      {!value && readOnly ? (
        <div className="editor-empty" style={{ height }}>
          <b>{emptyTitle ?? "Nothing to show yet"}</b>
          <span>{emptyText ?? ""}</span>
        </div>
      ) : (
        <div className="editor-body">
          <Editor
            height={expanded ? "100%" : height}
            language={language}
            theme="verishift"
            value={value}
            // Monaco on Windows emits CRLF; always store LF so the candidate (and its sha256)
            // does not depend on the editor's OS.
            onChange={(v) => onChange?.(toLF(v ?? ""))}
            onMount={(editor) => {
              editor.getModel()?.setEOL(0 /* EndOfLineSequence.LF */);
              ed.current = editor as unknown as Ed;
              setReady((n) => n + 1);
            }}
            options={{
              readOnly, minimap: { enabled: false }, fontSize: 12, fontFamily: "'JetBrains Mono Variable', Consolas, monospace",
              scrollBeyondLastLine: false, automaticLayout: true, lineNumbersMinChars: 3, glyphMargin: false,
              renderLineHighlight: "none", padding: { top: 8, bottom: 8 }, wordWrap: "off", folding: false, stickyScroll: { enabled: false },
            }}
          />
        </div>
      )}
    </div>
  );
}
