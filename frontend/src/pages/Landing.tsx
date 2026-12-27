import { useEffect, useRef, useState, type ReactNode } from "react";
import "@fontsource-variable/manrope";
import { Theme } from "@astryxdesign/core/theme";
import { Button } from "@astryxdesign/core/Button";
import { TopNav, TopNavItem } from "@astryxdesign/core/TopNav";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Mark, Wordmark } from "../ui/Brand";
import { Vortex } from "../landing/Vortex";
import { verishiftTheme } from "../landing/astryxTheme";
import { ThemeToggle } from "../ui/ThemeToggle";
import { useTheme } from "../theme";
import { COBOL, PY_V1, PY_V2, RULES } from "../data/sample";
import { mutateCandidate, verifyCandidate } from "../landing/demo";
import "../styles/landing.css";

const BEFORE = verifyCandidate(PY_V1, false)!;
const AFTER = verifyCandidate(PY_V2, false)!;
const MUTANTS = mutateCandidate(PY_V2, false)!;
const lines = (src: string, from: number, to: number) => src.split("\n").slice(from - 1, to).join("\n");
const after = (src: string, needle: string, n: number) => { const l = src.split("\n"); const i = l.findIndex((x) => x.includes(needle)); return l.slice(i, i + n).join("\n"); };
const jump = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });

function Nav() {
  const to = (id: string) => (e: { preventDefault(): void }) => {
    e.preventDefault();
    if (document.getElementById(id)) jump(id); else { window.location.hash = "/"; setTimeout(() => jump(id), 60); }
  };
  return (
    <header className="nav">
      <Theme theme={verishiftTheme} mode="dark">
        <div className="pill">
          <TopNav
            label="Main"
            heading={<a className="brand" href="#/" aria-label="VeriShift home"><Mark size={20} /><Wordmark height={15} /></a>}
            centerContent={<>
              <TopNavItem label="Product" href="#/" onClick={to("product")} />
              <TopNavItem label="How it works" href="#/" onClick={to("how")} />
              <TopNavItem label="Documentation" href="#/docs" />
            </>}
            endContent={<><ThemeToggle /><Button label="Open Workspace" variant="primary" href="#/projects" /></>}
          />
        </div>
      </Theme>
    </header>
  );
}

function Page({ children }: { children: ReactNode }) {
  const mode = useTheme();
  return <Theme theme={verishiftTheme} mode={mode}><div className="landing">{children}</div></Theme>;
}

const STACK = ["GnuCOBOL", "Python", "Pytest", "Docker", "Gemini"];

export function Landing() {
  return (
    <Page>
      <div className="hero">
        <Vortex />
        <Nav />
        <div className="hero-copy">
          <h1>Move off COBOL without losing behavior</h1>
          <p className="hero-sub">Every translation is run, compared and reviewed by you.</p>
          <div className="actions">
            <Button label="Open Workspace" variant="primary" size="lg" href="#/projects" />
            <Button label="See how it works" size="lg" onClick={() => jump("how")} />
          </div>
        </div>
        <div className="stack">
          <div className="marquee">
            {/* The second and later copies only make the loop seamless. */}
            {[0, 1, 2, 3].map((copy) => <ul key={copy} aria-label={copy ? undefined : "Built with"} aria-hidden={copy > 0}>{STACK.map((n) => <li key={n}>{n}</li>)}</ul>)}
          </div>
        </div>
      </div>
      <Workflow />
      <footer className="foot">
        <Wordmark height={14} />
        <p>The comparison on this page is an illustrative example. Real results appear in the workspace.</p>
        <a href="#/docs">Documentation</a>
      </footer>
    </Page>
  );
}

function Comparison() {
  const [fixed, setFixed] = useState(false);
  const results = fixed ? AFTER : BEFORE;
  const bad = results.filter((r) => !r.pass);
  const h = results.find((r) => r.id === "H-001")!;
  return (
    <>
      <div className="compare-head">
        <p>COBOL stores a rate of 5.255 as 5.25. A faithful-looking translation does not.</p>
        <SegmentedControl label="Candidate version" value={fixed ? "fixed" : "first"} onChange={(v) => setFixed(v === "fixed")}>
          <SegmentedControlItem value="first" label="First translation" />
          <SegmentedControlItem value="fixed" label="After the fix" />
        </SegmentedControl>
      </div>
      <div className="stage">
        <div className="stage-code"><h3>COBOL original</h3><pre>{lines(COBOL, 84, 85)}{"\n\n"}{lines(COBOL, 113, 120)}</pre></div>
        <div className="stage-code"><h3>Python candidate</h3><pre>{(fixed ? after(PY_V2, "rate = stored(", 1) : after(PY_V1, "rate = Decimal(parts", 1)).trim()}{"\n\n"}{after(PY_V2, "if balance > 0", 9).replace(/^ {8}/gm, "")}</pre></div>
        <div className="stage-evidence" aria-live="polite">
          <h3>Evidence</h3>
          <p className="big" data-bad={bad.length > 0}>{results.length - bad.length}/{results.length}</p>
          <p>cases match in this illustrative example</p>
          <dl>
            <div><dt>Input</dt><dd>{h.record}</dd></div>
            <div><dt>COBOL interest</dt><dd>{h.cobol.split("|")[3]}</dd></div>
            <div data-bad={!h.pass}><dt>Python interest</dt><dd>{h.python.split("|")[3]}</dd></div>
          </dl>
        </div>
      </div>
    </>
  );
}

const STAGES = [
  { name: "Understand", say: "Rules are read out of the source, each tied to its lines.", show: () => RULES.map((r) => `${r.id}  lines ${r.cobol.map((x) => [...new Set(x)].join("-")).join(", ").padEnd(16)}${r.name}`).join("\n") },
  { name: "Translate", say: "A Python candidate is written beside an untouched original.", show: () => after(PY_V2, "def stored", 4) + "\n\n" + after(PY_V2, "balance = stored", 3).replace(/^ {8}/gm, "") },
  { name: "Verify", say: "", show: () => "" },
  { name: "Challenge", say: "The candidate is deliberately broken to see whether the tests notice.", show: () => MUTANTS.map((m) => `${m.id}  ${m.killedBy.length ? "killed  " : "survived"}  ${m.from}  →  ${m.to}`).join("\n") },
  { name: "Review", say: "A developer accepts, edits or rejects. Edits make old evidence stale.", show: () => "candidate  accept | edit | reject\nevidence   bound to one exact candidate\nhistory    every version, with rollback\nexport     accepted code and evidence report" },
];

const VERIFY = 2;
const LAST = STAGES.length - 1;

/* Five connected steps. A dot travels to the next one and its content rises in.
   Hovering or focusing pauses it; choosing a step yourself stops it. */
function Workflow() {
  const [i, setI] = useState(0);
  const [auto, setAuto] = useState(true);
  const [seen, setSeen] = useState(false);
  const section = useRef<HTMLElement>(null);

  useEffect(() => {
    const io = new IntersectionObserver(([e]) => setSeen(e.isIntersecting), { threshold: 0.35 });
    io.observe(section.current!);
    return () => io.disconnect();
  }, []);

  const choose = (n: number) => { setAuto(false); setI((n + STAGES.length) % STAGES.length); };

  return (
    <section id="how" className="workflow" ref={section}>
      <span id="product" />
      <h2>From source to a decision</h2>
      <div className="flow">
        <div className="pipeline" role="tablist" aria-label="Workflow"
          onKeyDown={(e) => {
            const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
            if (!step) return;
            e.preventDefault();
            const n = (i + step + STAGES.length) % STAGES.length;
            choose(n);
            (e.currentTarget.querySelectorAll('[role="tab"]')[n] as HTMLElement).focus();
          }}>
          <div className="track" aria-hidden="true">
            <b className="travelled" style={{ transform: `scaleX(${i / LAST})` }} />
            {auto && seen && (
              <span key={i} className="run" data-last={i === LAST} style={{ left: `${(i / LAST) * 100}%`, ["--dwell" as string]: i === VERIFY ? "7s" : "4.5s" }}
                onAnimationEnd={(e) => { if (e.animationName === "dwell") setI((i + 1) % STAGES.length); }}>
                <b /><em />
              </span>
            )}
          </div>
          {STAGES.map((s, n) => (
            <button key={s.name} role="tab" id={`step-${n}`} aria-selected={n === i} aria-controls="step-panel" tabIndex={n === i ? 0 : -1} data-done={n < i} onClick={() => choose(n)}>
              <i />{s.name}
            </button>
          ))}
        </div>
        <div className="panel" role="tabpanel" id="step-panel" aria-labelledby={`step-${i}`}>
          <div key={i} className="rise">
            {i === VERIFY ? <Comparison /> : (
              <div className="stage-panel">
                <p>{STAGES[i].say}</p>
                <pre>{STAGES[i].show().split("\n").map((line, n) => <span key={n} style={{ animationDelay: `${120 + n * 70}ms` }}>{line || " "}</span>)}</pre>
              </div>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}

export function Docs() {
  return (
    <Page>
      <Nav />
      <main className="docs">
        <h1>Documentation</h1>
        <p>VeriShift translates COBOL to Python and compares the behaviour of both programs on the same inputs. The workspace uses your backend; the example on the home page is illustrative only.</p>
        <h2>The workflow</h2>
        <ol>
          <li>Create a project and upload COBOL and copybooks, import a GitHub repository, or import from a configured z/OSMF host.</li>
          <li>Choose an entry program, add test cases and start the modernization. Translation needs Gemini on the backend; a Python candidate you supply can be verified without it.</li>
          <li>Read the differences, test gaps and source-linked rules. Edit the Python and save it as a new version.</li>
          <li>Run verification again, then accept or reject. Accept is offered only when the server says the evidence is eligible.</li>
        </ol>
        <h2>What a result means</h2>
        <p>Matching cases are not proof of equivalence. Mock results mean nothing was executed. A surviving mutant is a gap in the tests, and a partial mutation analysis is labelled as partial.</p>
        <h2>Keyboard</h2>
        <p>Ctrl+B toggles the explorer and Ctrl+J the bottom panel. Panel edges can be dragged, or focused and moved with the arrow keys.</p>
      </main>
    </Page>
  );
}
