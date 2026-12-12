import Editor from "@monaco-editor/react";

interface Props {
  language: "cobol" | "python";
  value: string;
  onChange?: (v: string) => void;
  readOnly?: boolean;
  height?: string;
  label: string;
}

export const toLF = (s: string) => s.replace(/\r\n?/g, "\n");

export function CodeEditor({ language, value, onChange, readOnly, height = "360px", label }: Props) {
  return (
    <div className="editor" aria-label={label}>
      <div className="editor-label">{label}{readOnly ? " (read-only)" : ""}</div>
      <Editor
        height={height}
        language={language}
        value={value}
        // Monaco on Windows emits CRLF; always store LF so the candidate (and its sha256)
        // does not depend on the editor's OS.
        onChange={(v) => onChange?.(toLF(v ?? ""))}
        onMount={(editor) => editor.getModel()?.setEOL(0 /* EndOfLineSequence.LF */)}
        options={{ readOnly, minimap: { enabled: false }, fontSize: 13, scrollBeyondLastLine: false }}
      />
    </div>
  );
}
