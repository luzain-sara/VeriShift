// Bundle Monaco locally (no CDN) so the demo works offline.
import * as monaco from "monaco-editor"; // package root includes the Python language
import EditorWorker from "monaco-editor/editor/editor.worker.js?worker";
import { loader } from "@monaco-editor/react";

(self as unknown as { MonacoEnvironment: unknown }).MonacoEnvironment = {
  getWorker: () => new EditorWorker(),
};

// Minimal COBOL highlighting (Monaco has no built-in COBOL language).
monaco.languages.register({ id: "cobol" });
monaco.languages.setMonarchTokensProvider("cobol", {
  ignoreCase: true,
  tokenizer: {
    root: [
      [/^.{6}\*.*$/, "comment"],
      [/\*>.*$/, "comment"],
      [/\b(IDENTIFICATION|ENVIRONMENT|DATA|PROCEDURE|DIVISION|SECTION|PROGRAM-ID|WORKING-STORAGE|FILE|FD|SELECT|ASSIGN|PIC|PICTURE|VALUE|MOVE|TO|COMPUTE|ROUNDED|IF|ELSE|END-IF|PERFORM|UNTIL|VARYING|END-PERFORM|ACCEPT|DISPLAY|READ|WRITE|OPEN|CLOSE|INPUT|OUTPUT|STOP|RUN|EVALUATE|WHEN|END-EVALUATE|ADD|SUBTRACT|MULTIPLY|DIVIDE|GIVING|INTO|FROM|BY|NOT|AND|OR|FUNCTION|GOBACK|CONTINUE|EXIT|END-READ|AT|END|ON|SIZE|ERROR)\b/, "keyword"],
      [/"[^"]*"|'[^']*'/, "string"],
      [/\b\d+(\.\d+)?\b/, "number"],
    ],
  },
});

// Light editor theme that matches the interface tokens.
monaco.editor.defineTheme("verishift", {
  base: "vs",
  inherit: true,
  rules: [
    { token: "keyword", foreground: "6200EA", fontStyle: "bold" },
    { token: "string", foreground: "16834B" },
    { token: "number", foreground: "B45309" },
    { token: "comment", foreground: "71717A", fontStyle: "italic" },
  ],
  colors: {
    "editor.background": "#FFFFFF",
    "editor.foreground": "#171717",
    "editorLineNumber.foreground": "#9A9AA5",
    "editorLineNumber.activeForeground": "#171717",
    "editor.lineHighlightBackground": "#F7F7F8",
    "editor.selectionBackground": "#EDE3FC",
    "editorGutter.background": "#FFFFFF",
    "scrollbarSlider.background": "#C9C9CF55",
  },
});

loader.config({ monaco });
