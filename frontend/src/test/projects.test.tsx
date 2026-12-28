import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { App } from "../App";
import { mockFetch } from "./fetchMock";

const project = { id: 3, name: "Batch", description: "", created_at: "2026-12-27T10:00:00Z" };
const routes = (extra: Record<string, unknown> = {}) => mockFetch({
  "GET /api/projects": [], "GET /api/runs": [], ...extra,
});
const picked = (path: string) => Object.assign(new File(["x"], path.split("/").pop()!), { webkitRelativePath: path });
const open = (hash: string) => { window.location.hash = hash; return render(<App />); };
const create = () => screen.getByRole("button", { name: "Create project" });

beforeEach(() => localStorage.clear());

describe("projects page", () => {
  it("lists real projects in the four columns, without the form", async () => {
    routes({
      "GET /api/projects": [project],
      "GET /api/projects/3": { ...project, snapshots: [{ id: 9 }], runs: [] },
      "GET /api/projects/3/files?snapshot_id=9": { files: [{ program_ids: ["A"] }, { program_ids: [] }] },
    });
    open("#/projects");
    const row = (await screen.findByRole("button", { name: "Batch" })).closest("tr")!;
    expect(within(row).getAllByRole("cell").map((c) => c.textContent)).toEqual(["Batch", "Imported", "1", "Not yet"]);
    expect(screen.getAllByRole("columnheader").slice(0, 4).map((c) => c.textContent)).toEqual(["Name", "Status", "Programs", "Last opened"]);
    expect(screen.queryByRole("form", { name: "Import source" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /New project/ }));
    expect(await screen.findByRole("form", { name: "Import source" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("form", { name: "Import source" })).toBeNull());
  });

  it("keeps folders, takes any letter case, lists ignored files and says why it is disabled", async () => {
    const calls = routes({ "POST /api/projects": { id: 3 }, "POST /api/projects/3/import": { snapshot: { id: 9 } } });
    open("#/projects/new");
    expect(create()).toBeDisabled();
    expect(screen.getByText("Enter a project name.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Folder"), { target: { files: ["repo/src/A.CBL", "repo/copy/B.Cpy", "repo/c.cob", "repo/jcl/RUN.JCL", "repo/README.md", "repo/.git/config"].map(picked) } });
    expect(screen.getByLabelText(/Project name/)).toHaveValue("repo");
    const tree = within(screen.getByRole("group", { name: "Files to import" }));
    await waitFor(() => expect(tree.getByTitle("c.cob")).toBeInTheDocument());
    for (const name of ["A.CBL", "B.Cpy"]) expect(tree.getByTitle(name)).toBeInTheDocument();
    for (const folder of ["src", "copy"]) expect(tree.getByText(folder)).toBeInTheDocument();
    expect(tree.queryByTitle("RUN.JCL")).toBeNull();
    expect(screen.getByRole("list", { name: "Ignored files" })).toHaveTextContent("jcl/RUN.JCL");
    expect(screen.getByText(/1 files in hidden folders/)).toBeInTheDocument();
    fireEvent.click(create());
    await waitFor(() => expect(window.location.hash).toBe("#/workspace?project=3"));
    expect((calls.find((c) => c.path === "/api/projects/3/import")!.body as { files: { path: string }[] }).files.map((f) => f.path)).toEqual(["src/A.CBL", "copy/B.Cpy", "c.cob"]);
  });

  it("sends only the repository URL when the optional fields are empty, and shows the server's refusal", async () => {
    const calls = routes({
      "POST /api/projects": { id: 3 },
      "POST /api/projects/3/import-git": () => ({ status: 422, json: { detail: { code: "invalid_repository", message: "only github.com is allowed" } } }),
    });
    open("#/projects/new");
    fireEvent.click(screen.getByRole("button", { name: /Import from Git/ }));
    const url = screen.getByLabelText(/Repository URL/);
    fireEvent.change(url, { target: { value: "https://github.com/o/batch.git" } });
    fireEvent.blur(url);
    fireEvent.click(create());
    expect(await screen.findByRole("alert")).toHaveTextContent("The project was created, but nothing was imported: only github.com is allowed");
    fireEvent.click(create());
    await waitFor(() => expect(calls.filter((c) => c.path === "/api/projects/3/import-git")).toHaveLength(2));
    expect(calls.filter((c) => c.path === "/api/projects")).toContainEqual(expect.objectContaining({ method: "POST", body: { name: "batch" } }));
    expect(calls.filter((c) => c.method === "POST" && c.path === "/api/projects")).toHaveLength(1);
    expect(calls.find((c) => c.path.endsWith("import-git"))!.body).toEqual({ repository_url: "https://github.com/o/batch.git" });
  });
});
