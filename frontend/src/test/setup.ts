import "@testing-library/jest-dom/vitest";
import { afterEach, vi } from "vitest";
import { cleanup, configure } from "@testing-library/react";
import { createElement } from "react";

// screens are loaded lazily, and the first load can take over the 1 s default on a busy machine
configure({ asyncUtilTimeout: 5000 });

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

// Monaco does not run in jsdom: replace the editor with a textarea for tests.
vi.mock("@monaco-editor/react", () => ({
  default: ({ value, onChange, options }: { value: string; onChange?: (v: string) => void; options?: { readOnly?: boolean } }) =>
    createElement("textarea", {
      "data-testid": "monaco", value, readOnly: options?.readOnly,
      onChange: (e: { target: { value: string } }) => onChange?.(e.target.value),
    }),
  DiffEditor: () => createElement("div", { "data-testid": "diff" }),
  loader: { config: () => {} },
}));

// The local Monaco bundle needs a real browser too.
vi.mock("../ide/monaco", () => ({ monaco: {} }));
