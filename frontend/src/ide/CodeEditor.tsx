import { useEffect, useRef, useState } from "react";
import Editor, { type OnMount } from "@monaco-editor/react";
import "./monaco";
import { useTheme } from "../theme";

export interface Mark_ { from: number; to: number; kind: "rule" | "rule-on" | "fail" | "warn"; hover?: string }

export const editorOptions = (fontSize: number, wrap: boolean) => ({
  fontFamily: "'JetBrains Mono Variable', monospace",
  fontSize,
  lineHeight: Math.round(fontSize * 1.65),
  minimap: { enabled: false },
  wordWrap: wrap ? ("on" as const) : ("off" as const),
  scrollBeyondLastLine: false,
  automaticLayout: true,
  lineNumbersMinChars: 3,
  lineDecorationsWidth: 10,
  glyphMargin: false,
  folding: false,
  renderLineHighlight: "line" as const,
  overviewRulerBorder: false,
  padding: { top: 8, bottom: 8 },
  stickyScroll: { enabled: false },
});

type Instance = Parameters<OnMount>[0];

export function CodeEditor({ path, value, language, readOnly, marks = [], reveal, onChange, fontSize, wrap }: {
  path: string; value: string; language: string; readOnly?: boolean; marks?: Mark_[];
  reveal?: { line: number; n: number } | null; onChange?: (v: string) => void; fontSize: number; wrap: boolean;
}) {
  const mode = useTheme();
  const [editor, setEditor] = useState<Instance | null>(null);
  const collection = useRef<ReturnType<Instance["createDecorationsCollection"]> | null>(null);

  useEffect(() => {
    if (!editor) return;
    collection.current ??= editor.createDecorationsCollection();
    collection.current.set(marks.map((m) => ({
      range: { startLineNumber: m.from, startColumn: 1, endLineNumber: m.to, endColumn: 1 },
      options: { isWholeLine: true, className: `ln-${m.kind}`, linesDecorationsClassName: `gut-${m.kind}`, hoverMessage: m.hover ? { value: m.hover } : undefined },
    })));
  }, [editor, marks, value]);

  useEffect(() => {
    if (editor && reveal) {
      editor.revealLineInCenter(reveal.line);
      editor.setPosition({ lineNumber: reveal.line, column: 1 });
    }
  }, [editor, reveal?.line, reveal?.n]);

  return (
    <Editor
      key={path}
      path={path}
      value={value}
      language={language}
      theme={`verishift-${mode}`}
      keepCurrentModel
      loading={<div className="loading">Loading editor</div>}
      onMount={(e) => {
        // A retained model may predate a rollback made while this file was closed.
        if (e.getValue() !== value) e.setValue(value);
        collection.current = null;
        setEditor(e);
      }}
      onChange={(v) => onChange?.(v ?? "")}
      options={{ ...editorOptions(fontSize, wrap), readOnly, domReadOnly: readOnly, ariaLabel: path }}
    />
  );
}
