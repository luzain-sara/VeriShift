import "@testing-library/jest-dom/vitest";
import { afterEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";
import { createElement } from "react";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

// Monaco does not run in jsdom: replace the editor with a textarea for tests.
vi.mock("@monaco-editor/react", () => ({
  default: ({ value, onChange, options }: { value: string; onChange?: (v: string) => void; options?: { readOnly?: boolean } }) =>
    createElement("textarea", {
      "data-testid": "monaco", value, readOnly: options?.readOnly,
      onChange: (e: { target: { value: string } }) => onChange?.(e.target.value),
    }),
  loader: { config: () => {} },
}));
