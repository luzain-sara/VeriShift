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
      [/\b(IDENTIFICATION|ENVIRONMENT|DATA|PROCEDURE|DIVISION|SECTION|PROGRAM-ID|WORKING-STORAGE|FILE|FD|SELECT|ASSIGN|PIC|PICTURE|VALUE|MOVE|TO|COMPUTE|ROUNDED|IF|ELSE|END-IF|PERFORM|UNTIL|VARYING|END-PERFORM|ACCEPT|DISPLAY|READ|WRITE|OPEN|CLOSE|INPUT|OUTPUT|STOP|RUN|EVALUATE|WHEN|END-EVALUATE|ADD|SUBTRACT|MULTIPLY|DIVIDE|GIVING|INTO|FROM|BY|NOT|AND|OR)\b/, "keyword"],
      [/"[^"]*"|'[^']*'/, "string"],
      [/\b\d+(\.\d+)?\b/, "number"],
    ],
  },
});

loader.config({ monaco });
