/* Opt-in: drives the real screens against a running backend through the running Vite proxy.
   VITE_E2E_URL=http://localhost:5199 VITE_E2E_FIXTURE=<json> npm test -- src/test/live.test.tsx
   Monaco is the textarea mock from setup.ts, so this checks behaviour, not appearance. */
import { readFileSync } from "node:fs";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { App } from "../App";
import { modulesOf } from "../lib/bundle";

const base = import.meta.env.VITE_E2E_URL as string | undefined;

it.skipIf(!base)("project import to re-approval against the real backend", async () => {
  const fx = JSON.parse(readFileSync(import.meta.env.VITE_E2E_FIXTURE as string, "utf8")) as {
    files: Record<string, string>; entry: string; cases: unknown[]; python: string; edited: string;
  };
  const real = globalThis.fetch;
  vi.stubGlobal("fetch", (path: string, init?: RequestInit) => real(base + path, init));
  const api = async (path: string) => (await fetch(path)).json();
  const long = { timeout: 240_000, interval: 500 };
  const step = (name: string) => process.stdout.write(`STEP ${name}\n`);
  localStorage.setItem("vs.reviewer", "E2E reviewer");
  window.location.hash = "#/projects/new";
  render(<App />);

  const form = await screen.findByRole("form", { name: "Import source" });
  fireEvent.change(within(form).getByLabelText("Project name"), { target: { value: "e2e" } });
  const picked = Object.entries(fx.files).map(([path, text]) => Object.assign(new File([text], path.split("/").pop()!), { webkitRelativePath: `root/${path}` }));
  fireEvent.change(within(form).getByLabelText("Files"), { target: { files: picked } });
  fireEvent.click(within(form).getByRole("button", { name: "Create project" }));

  await waitFor(() => expect(window.location.hash).toBe("#/workspace?project=1"), long);
  fireEvent.click(await screen.findByRole("button", { name: "e2e" }, long));
  const entry = await screen.findByLabelText("Entry program", {}, long);
  step("project imported");
  await waitFor(() => expect(screen.getAllByRole("option").length).toBeGreaterThan(1), long);
  fireEvent.change(entry, { target: { value: fx.entry } });
  fireEvent.click(await screen.findByRole("button", { name: "Verify existing Python" }, long));
  const start = await screen.findByRole("form", { name: "Start modernization" });
  fireEvent.change(within(start).getByLabelText(/Test cases/), { target: { value: JSON.stringify(fx.cases) } });
  fireEvent.change(within(start).getByLabelText(/Python candidate/), { target: { value: fx.python } });
  fireEvent.click(within(start).getByRole("button", { name: "Create verification run" }));
  await waitFor(() => expect(window.location.hash).toMatch(/workspace\?run=\d+/), long);
  const id = Number(window.location.hash.split("=")[1]);

  const verify = async (outcome = "3 of 3 cases match") => {
    const button = await screen.findByRole("button", { name: "Run Verification" });
    await waitFor(() => expect(button).toBeEnabled(), long);
    await act(async () => { fireEvent.click(button); });
    await screen.findAllByText("Verification queued.", {}, long);
    await waitFor(async () => expect((await api(`/api/runs/${id}`)).status).toBe("completed"), long);
    await waitFor(() => expect(screen.getByText(outcome, { selector: "footer span" })).toBeInTheDocument(), long);
  };
  await verify();
  step(`run ${id} verified in Docker`);
  const run = await api(`/api/runs/${id}`);
  expect(run.evidence.execution_mode).toBe("docker");
  expect(run.source_files.filter((f: { language: string }) => f.language === "python").length).toBeGreaterThan(1);

  const approve = async () => {
    window.location.hash = `#/review?run=${id}`;
    const button = await screen.findByRole("button", { name: /^Accept$/ }, long);
    await waitFor(() => expect(button).toBeEnabled(), long);
    await act(async () => { fireEvent.click(button); });
    await screen.findAllByText(/Approval recorded/, {}, long);
    expect((await api(`/api/runs/${id}/export`)).latest_human_decision).toBe("approve");
  };
  await approve();
  step("approved");

  window.location.hash = `#/workspace?run=${id}`;
  const picker = await screen.findByRole("combobox", { name: "Python module" }, long);
  const before = modulesOf(fx.python), after = modulesOf(fx.edited);
  const changed = after.find((m, i) => m.text !== before[i].text)!;
  fireEvent.change(picker, { target: { value: `modern/${changed.path}` } });
  const editor = () => (screen.getAllByTestId("monaco") as HTMLTextAreaElement[])[1];
  fireEvent.change(editor(), { target: { value: changed.text } });
  const save = await screen.findByRole("button", { name: "Save candidate" });
  await waitFor(() => expect(save).toBeEnabled(), long);
  await act(async () => { fireEvent.click(save); });
  await screen.findAllByText(/Candidate saved/, {}, long);
  expect((await api(`/api/runs/${id}`)).python_source).toBe(fx.edited);
  expect((await api(`/api/runs/${id}/export`)).latest_human_decision).not.toBe("approve");
  step("edit saved, approval retired");

  // the edited helper really behaves differently: the difference is reported and approval is refused
  await verify("1 of 3 cases differ");
  window.location.hash = `#/assurance?run=${id}`;
  expect(await screen.findAllByText("Differs", {}, long)).not.toHaveLength(0);
  window.location.hash = `#/review?run=${id}`;
  expect(await screen.findByRole("button", { name: /^Accept$/ }, long)).toBeDisabled();
  step("difference shown, approval refused");

  const back = await screen.findByRole("button", { name: "Roll back to v1" }, long);
  await waitFor(() => expect(back).toBeEnabled(), long);
  await act(async () => { fireEvent.click(back); });
  await screen.findAllByText("Version 1 restored.", {}, long);
  expect((await api(`/api/runs/${id}`)).python_source).toBe(fx.python);
  window.location.hash = `#/workspace?run=${id}`;
  await verify();
  await approve();
  const exported = await api(`/api/runs/${id}/export`);
  expect(exported.run.python_source).toBe(fx.python);
  expect(exported.run.trust.approval_eligible).toBe(true);
  step("rolled back, re-verified, re-approved, export checked");
}, 900_000);

/* SIMULATED: the backend runs with a fake model and a fake runner, so nothing is translated or executed.
   It checks that the screens follow a translation through, and never present its results as verified. */
it.skipIf(!import.meta.env.VITE_E2E_SIM)("a translated run against a simulating backend", async () => {
  const base = import.meta.env.VITE_E2E_SIM as string;
  const real = globalThis.fetch;
  vi.stubGlobal("fetch", (path: string, init?: RequestInit) => real(base + path, init));
  localStorage.setItem("vs.reviewer", "E2E reviewer");
  window.location.hash = "#/projects";
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Single COBOL program" }));
  const form = screen.getByRole("form", { name: "Start modernization" });
  fireEvent.change(within(form).getByLabelText("COBOL source"), { target: { value: "* Synthetic reference\n" } });
  fireEvent.change(within(form).getByLabelText(/Test cases/), { target: { value: JSON.stringify([10, 60].map((d) => ({ id: `I${d}`, stdin: `L001|100.00|5.00|${d}\nEND\n`, origin: "initial" }))) } });
  fireEvent.click(within(form).getByRole("button", { name: "Start modernization" }));
  await waitFor(() => expect(window.location.hash).toMatch(/workspace\?run=\d+/), { timeout: 30_000 });
  await screen.findByText("Mock results, nothing was executed", { selector: "footer span" }, { timeout: 60_000 });
  expect(await screen.findByRole("combobox", { name: "Python module" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "R-PENALTY" })).toBeInTheDocument();
  expect(screen.getByRole("log", { name: "Activity" }).textContent).toMatch(/queued|translating|comparing|awaiting_review/);
  window.location.hash = `#/review?${window.location.hash.split("?")[1]}`;
  expect(await screen.findByRole("button", { name: /^Accept$/ })).toBeDisabled();
  process.stdout.write("STEP simulated translation shown as mock, approval refused\n");
}, 120_000);
