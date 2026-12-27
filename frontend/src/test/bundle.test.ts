import { describe, expect, it } from "vitest";
import { moduleLine, modulesOf, withModule } from "../lib/bundle";
import { cobolLocation } from "../lib/view";

export const BUNDLE = "# verishift: python-bundle entry=main.py\n# verishift: file=main.py\nfrom tax import rate\nprint(rate())\n\n# verishift: file=tax.py\ndef rate():\n    return 1\n";

describe("python bundle", () => {
  it("rebuilds the exact source when a module is written back unchanged", () => {
    for (const m of modulesOf(BUNDLE)) expect(withModule(BUNDLE, m.path, m.text)).toBe(BUNDLE);
  });
  it("changes only the edited module", () => {
    expect(withModule(BUNDLE, "tax.py", "def rate():\n    return 2\n")).toBe(BUNDLE.replace("return 1", "return 2"));
    const first = modulesOf(BUNDLE)[0].text;
    expect(withModule(BUNDLE, "main.py", first + "# end\n")).toBe(BUNDLE.replace("\n\n# verishift: file=tax.py", "\n\n# end\n# verishift: file=tax.py"));
  });
  it("maps a line of the whole candidate to its module", () => {
    expect(moduleLine(modulesOf(BUNDLE), 8)).toEqual({ path: "tax.py", line: 2 });
  });
  it("leaves a single file alone and maps linked COBOL lines to their file", () => {
    expect(modulesOf("x = 1\n")).toEqual([{ path: "program.py", text: "x = 1\n", offset: 0 }]);
    expect(cobolLocation([{ start: 10, end: 20, path: "LIB.cpy", path_start: 1, path_end: 11 }], 12)).toEqual({ path: "LIB.cpy", line: 3 });
  });
});
