// Bundle Monaco locally (no CDN). Adapted from the existing frontend's setup.
import * as monaco from "monaco-editor";
import EditorWorker from "monaco-editor/editor/editor.worker.js?worker";
import JsonWorker from "monaco-editor/language/json/json.worker.js?worker";
import { loader } from "@monaco-editor/react";

(self as unknown as { MonacoEnvironment: unknown }).MonacoEnvironment = { getWorker: (_id: string, label: string) => (label === "json" ? new JsonWorker() : new EditorWorker()) };

monaco.languages.register({ id: "cobol" });
monaco.languages.setMonarchTokensProvider("cobol", {
  ignoreCase: true,
  tokenizer: {
    root: [
      [/^.{6}\*.*$/, "comment"],
      [/>>.*$/, "comment"],
      [/\b(IDENTIFICATION|ENVIRONMENT|DATA|PROCEDURE|DIVISION|SECTION|PROGRAM-ID|WORKING-STORAGE|LINKAGE|COPY|CALL|USING|PIC|VALUE|MOVE|TO|COMPUTE|ROUNDED|IF|ELSE|END-IF|PERFORM|UNTIL|END-PERFORM|ACCEPT|DISPLAY|UNSTRING|DELIMITED|END-UNSTRING|STOP|RUN|GOBACK|NOT|OR|AND|FUNCTION|INTO|BY|FROM|OCCURS|TIMES)(?![\w-])/, "keyword"],
      [/[A-Z][A-Z0-9]*(-[A-Z0-9]+)+/, "identifier"],
      [/"[^"]*"|'[^']*'/, "string"],
      [/\b\d+(\.\d+)?\b/, "number"],
    ],
  },
});

// Monaco needs literal hex values; these mirror the tokens in tokens.css.
monaco.editor.defineTheme("verishift-dark", {
  base: "vs-dark",
  inherit: true,
  rules: [
    { token: "keyword", foreground: "F4F2EC", fontStyle: "bold" },
    { token: "identifier", foreground: "C7C9C8" },
    { token: "string", foreground: "A8C7A0" },
    { token: "number", foreground: "D9B98A" },
    { token: "comment", foreground: "666B6E" },
  ],
  colors: {
    "editor.background": "#0F1011",
    "editor.foreground": "#C7C9C8",
    "editorLineNumber.foreground": "#4A4E51",
    "editorLineNumber.activeForeground": "#E9E8E4",
    "editor.lineHighlightBackground": "#17191A",
    "editor.lineHighlightBorder": "#00000000",
    "editor.selectionBackground": "#34393C",
    "editorIndentGuide.background1": "#1F2224",
    "editorGutter.background": "#0F1011",
    "scrollbarSlider.background": "#2B2F3199",
    "diffEditor.insertedTextBackground": "#6FCF9722",
    "diffEditor.removedTextBackground": "#FF6B5722",
  },
});

monaco.editor.defineTheme("verishift-light", {
  base: "vs",
  inherit: true,
  rules: [
    { token: "keyword", foreground: "1F3FA6", fontStyle: "bold" },
    { token: "identifier", foreground: "33383D" },
    { token: "string", foreground: "0B7A3B" },
    { token: "number", foreground: "B4530A" },
    { token: "comment", foreground: "7A8087" },
  ],
  colors: {
    "editor.background": "#FEFEFD",
    "editor.foreground": "#22262A",
    "editorLineNumber.foreground": "#A3A8AE",
    "editorLineNumber.activeForeground": "#111315",
    "editor.lineHighlightBackground": "#F2F3F4",
    "editor.lineHighlightBorder": "#00000000",
    "editorGutter.background": "#FEFEFD",
    "scrollbarSlider.background": "#C9CDD199",
    "diffEditor.insertedTextBackground": "#1F8A4C22",
    "diffEditor.removedTextBackground": "#C9301C22",
  },
});

loader.config({ monaco });
export { monaco };
