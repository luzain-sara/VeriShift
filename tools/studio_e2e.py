"""Drive the real Studio in a real browser through the banking workflow.

    python tools/studio_e2e.py [--channel msedge] [--shots DIR]

Starts the backend and the Vite dev server itself. The backend runs programs in the real Docker sandbox.
Python candidates here are the hand-written ones; no model is called. Needs: pip install playwright.
Exit 0 when every check passes."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "samples" / "banking"
API, WEB = 8791, 5179


def serve() -> None:
    sys.path.insert(0, str(ROOT / "backend"))
    os.chdir(ROOT / "backend")
    import uvicorn
    from app.executor import sandbox
    from app.main import app

    available, reason = sandbox.docker_available()
    if not available:
        raise SystemExit(f"Real Docker is required: {reason}")
    uvicorn.run(app, host="127.0.0.1", port=API, log_level="warning")


def wait_for(url: str) -> None:
    for _ in range(120):
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"{url} did not come up")


def main() -> int:
    args = argparse.ArgumentParser()
    args.add_argument("--channel", default=None)
    args.add_argument("--shots", default="studio-shots")
    args.add_argument("--serve", action="store_true")
    args = args.parse_args()
    if args.serve:
        serve()
        return 0
    from playwright.sync_api import expect, sync_playwright

    shots = Path(args.shots).resolve()
    shots.mkdir(parents=True, exist_ok=True)
    env = os.environ | {"VERISHIFT_DB_PATH": str(Path(tempfile.mkdtemp()) / "studio.db"), "GEMINI_API_KEY": "",
                        "VERISHIFT_API_URL": f"http://127.0.0.1:{API}"}
    command = [sys.executable, __file__, "--serve"]
    start_backend = lambda: subprocess.Popen(command, env=env)
    backend = start_backend()
    web = subprocess.Popen([shutil.which("node"), "node_modules/vite/bin/vite.js", "--port", str(WEB), "--strictPort",
                            "--host", "127.0.0.1"], cwd=ROOT / "frontend", env=env, stdout=subprocess.DEVNULL)
    results, problems = [], []
    base = f"http://127.0.0.1:{WEB}/#"

    def api(path, body=None):
        request = urllib.request.Request(f"http://127.0.0.1:{API}{path}", headers={"Content-Type": "application/json"},
                                         data=None if body is None else json.dumps(body).encode())
        return json.load(urllib.request.urlopen(request, timeout=30))

    def check(name, action):
        try:
            detail = action()
            results.append(("PASS", name, detail or ""))
        except Exception as error:  # noqa: BLE001  (every failure is reported, later checks still run)
            results.append(("FAIL", name, " ".join(str(error).split())[:400]))
            page.screenshot(path=str(shots / f"fail-{len(results)}.png"))
        print(*results[-1], sep=" | ", flush=True)

    try:
        wait_for(f"http://127.0.0.1:{API}/api/health")
        wait_for(f"http://127.0.0.1:{WEB}/")
        with sync_playwright() as play:
            browser = play.chromium.launch(channel=args.channel)
            page = browser.new_page(viewport={"width": 1600, "height": 1000}, accept_downloads=True)
            page.set_default_timeout(30000)
            expect.set_options(timeout=30000)
            posts = []  # every write the screen sends, to catch a double click sending two
            page.on("request", lambda r: r.method == "POST" and posts.append(r.url))
            slow = 600_000  # a real sandbox run with mutation testing takes minutes
            quiet = [False]  # set while the backend is deliberately stopped or a conflict is provoked
            page.on("console", lambda m: m.type == "error" and not quiet[0] and problems.append(f"console: {m.text[:200]}"))
            page.on("pageerror", lambda e: problems.append(f"page error: {str(e)[:200]}"))
            page.on("response", lambda r: r.status >= 400 and not quiet[0]
                    and problems.append(f"{r.status} {r.request.method} {r.url.split(str(WEB))[-1]}"))
            state = {}
            status = lambda: page.get_by_role("status", name="Review status")
            accept = lambda: page.get_by_role("button", name="Accept", exact=True)

            def import_repository():
                page.goto(f"{base}/projects/new")
                page.get_by_label("Project name (required)").fill("banking")
                folder = Path(tempfile.mkdtemp()) / "banking"
                shutil.copytree(BANK, folder, ignore=shutil.ignore_patterns("candidates", "suites", "*.md"))
                page.locator('input[aria-label="Folder"]').set_input_files(str(folder))
                page.get_by_role("button", name="Create project").click()
                expect(page.get_by_text("Ready for Python translation.")).to_be_visible(timeout=60000)
                state["project"] = int(page.url.split("project=")[1])
                files = api(f"/api/projects/{state['project']}/files")
                rules = page.get_by_text("Business rule extracted").count()
                assert rules, "no extracted rules are shown"
                page.screenshot(path=str(shots / "1-import.png"))
                return f"{len(files['files'])} files, {rules} rules shown"

            def no_translator():
                expect(page.get_by_role("button", name="Convert Repository to Python")).to_be_disabled()
                expect(page.get_by_text("The backend has no translator")).to_be_visible()
                return "conversion is disabled and says why"

            def create_run(stem, defect=False):
                page.goto(f"{base}/overview?project={state['project']}")
                page.get_by_text("Dependencies, runs, checkpoints and import").click()
                page.get_by_label("Entry program").select_option(f"{stem.upper()}.cbl")
                page.get_by_text("Advanced: run with your own test cases").click()
                source = (BANK / "candidates" / f"{stem}.py").read_text(encoding="utf-8")
                if defect:
                    source = source.replace('amount > Decimal("500.00")', 'amount >= Decimal("500.00")')
                page.get_by_label("Run name").fill(f"{stem}{' defect' if defect else ''}")
                page.get_by_label("Test cases (required)").fill((BANK / "suites" / f"{stem}.json").read_text("utf-8"))
                page.get_by_label("Python candidate (required)").fill(source)
                page.get_by_role("button", name="Create verification run").click()
                page.wait_for_url("**run=*")
                return int(page.url.split("run=")[1])

            def verify():
                posts.clear()
                page.get_by_role("button", name="Verify with these test cases").dblclick()
                done = page.get_by_text("Behavioral verification complete:")
                expect(done).to_be_visible(timeout=slow)
                for _ in range(1200):
                    run = api(f"/api/runs/{state['run']}")
                    if run["status"] in ("completed", "failed"):
                        break
                    time.sleep(0.5)
                assert run["status"] == "completed", run["status"]
                assert len(posts) == 1, f"a double click sent {len(posts)} requests: {posts}"
                return done.inner_text()

            def first_verification():
                state["run"] = create_run("acctpost")
                text = verify()
                expect(page.get_by_text("Mutation testing complete:")).to_be_visible(timeout=slow)
                page.screenshot(path=str(shots / "2-verified.png"))
                return f"{text}; {page.get_by_text('Mutation testing complete:').inner_text()}"

            def refresh():
                page.reload()
                expect(page.get_by_text("Behavioral verification complete:")).to_be_visible()
                return "results survive a reload"

            def open_review():
                page.goto(f"{base}/review?run={state['run']}")
                page.get_by_label("Your name").fill("e2e script, not a human")

            def approve():
                open_review()
                expect(status()).to_have_text("Awaiting review")
                posts.clear()
                accept().dblclick()
                expect(status()).to_have_text("Verified and approved")
                expect(accept()).to_be_disabled()
                assert len(posts) == 1, f"a double click sent {len(posts)} approvals"
                page.screenshot(path=str(shots / "3-approved.png"))

            def export():
                with page.expect_download() as download:
                    page.get_by_role("link", name="Evidence report").click()
                exported = shots / "approved-evidence.json"
                download.value.save_as(str(exported))
                data = json.loads(exported.read_text("utf-8"))
                assert data["latest_human_decision"] == "approve", data["latest_human_decision"]
                view = data["evidence_view"]
                assert view["acceptance"]["verified_acceptance"] is True
                assert view["execution"]["status"] == "real_sandbox"
                assert view["execution"]["coverage"] == "complete"
                return f"run {data['run']['id']}, decision approve"

            def reverify_needs_new_approval():
                page.goto(f"{base}/workspace?run={state['run']}")
                before = api(f"/api/runs/{state['run']}/evidence")["trust"]["evidence_revision"]
                page.get_by_role("button", name="Verify with these test cases").click()
                for _ in range(1200):
                    view = api(f"/api/runs/{state['run']}/evidence")
                    if view["status"] == "completed" and view["trust"]["evidence_revision"] not in (None, before):
                        break
                    time.sleep(0.5)
                open_review()
                expect(status()).to_have_text("Awaiting review")
                accept().click()
                expect(status()).to_have_text("Verified and approved")
                return "new revision, approved again"

            def stale_screen_conflict():
                run = state["run"]
                open_review()
                api(f"/api/runs/{run}/reviews", {"reviewer": "other", "decision": "needs_changes"})
                page.reload()
                expect(accept()).to_be_enabled()
                before = api(f"/api/runs/{run}/evidence")
                api(f"/api/runs/{run}/reverify", {"expected_candidate_sha256": before["candidate_sha256"]})
                for _ in range(1200):
                    view = api(f"/api/runs/{run}/evidence")
                    if view["status"] == "completed" and view["trust"]["evidence_revision"] not in (
                            None, before["trust"]["evidence_revision"]):
                        break
                    time.sleep(0.5)
                quiet[0] = True
                try:
                    accept().click()  # the screen still holds the old revision
                    expect(page.get_by_text("Review failed:")).to_be_visible()
                    expect(status()).not_to_have_text("Verified and approved")
                finally:
                    quiet[0] = False
                expect(accept()).to_be_enabled()
                return page.get_by_text("Review failed:").inner_text()[:160]

            def edit_invalidates():
                page.goto(f"{base}/workspace?run={state['run']}")
                # the editor virtualizes lines, so click the Python pane itself rather than any one line
                pane = page.locator(".ed", has_text="Python candidate v")
                pane.locator(".monaco-editor").click(position={"x": 200, "y": 40})
                page.keyboard.press("Control+End")
                page.keyboard.press("Enter")
                page.keyboard.type("# reviewed edit")
                page.get_by_role("button", name="Save candidate").click()
                expect(page.get_by_role("status").filter(has_text="Candidate saved.")).to_be_visible()
                open_review()
                expect(accept()).to_be_disabled()
                expect(status()).not_to_have_text("Verified and approved")
                page.goto(f"{base}/workspace?run={state['run']}")
                verify()
                open_review()
                accept().click()
                expect(status()).to_have_text("Verified and approved")
                return "edit blocked approval until it was verified and approved again"

            def defect():
                state["run"] = create_run("acctpost", defect=True)
                text = verify()
                open_review()
                expect(accept()).to_be_disabled()
                expect(page.get_by_text("Accept is unavailable:")).to_be_visible()
                page.screenshot(path=str(shots / "4-defect.png"))
                return text

            def second_program():
                state["run"] = create_run("intpost")
                text = verify()
                page.get_by_role("button", name="Generate targeted tests").click()
                expect(page.get_by_text("test proposals").or_(page.get_by_text("No test could be proposed")).first
                       ).to_be_visible()
                return text

            def switching():
                page.goto(f"{base}/projects")
                page.get_by_role("button", name="banking", exact=True).click()
                expect(page.get_by_text("ACCTPOST.cbl").first).to_be_visible()
                page.get_by_text("Runs and single programs").count()
                page.goto(f"{base}/workspace?run={state['run']}")
                expect(page.get_by_text("Behavioral verification complete:")).to_be_visible()
                return "project and run switching keep their own results"

            def reject():
                open_review()
                page.get_by_role("button", name="Reject", exact=True).click()
                expect(status()).to_have_text("Rejected")
                view = api(f"/api/runs/{state['run']}/evidence")
                assert view["acceptance"]["verified_acceptance"] is False, view["acceptance"]
                return "rejected is not verified acceptance"

            def views_and_menus():
                page.goto(f"{base}/overview?project={state['project']}")
                page.get_by_text("Dependencies, runs, checkpoints and import").click()
                expect(page.get_by_role("table", name="Dependencies")).to_be_visible()
                page.goto(f"{base}/workspace?run={state['run']}")
                terminal = page.get_by_label("Terminal command")
                terminal.fill("status")
                terminal.press("Enter")
                expect(page.get_by_text(f"run {state['run']}: completed")).to_be_visible()
                page.get_by_role("button", name="Settings").click()
                page.get_by_label("Wrap long lines").click()
                page.get_by_role("button", name="Settings").click()
                page.get_by_role("button", name="Account").click()
                expect(page.get_by_role("menuitem", name="All projects")).to_be_visible()
                expect(page.get_by_text("Sign out")).to_have_count(0)  # there is no sign-in to sign out of
                page.get_by_role("menuitem", name="All projects").click()
                page.wait_for_url("**/projects")
                return "dependencies, terminal, settings and account menu work"

            def started(run):
                page.get_by_role("button", name="Verify with these test cases").click()
                for _ in range(600):
                    status_now = api(f"/api/runs/{run}")["status"]
                    if status_now != "pending":
                        break
                    time.sleep(0.1)
                assert status_now == "running", f"the run was not observed running: {status_now}"

            def refresh_and_switch_while_running():
                other = state["run"]  # a finished run to switch to
                run = create_run("acctpost")
                started(run)
                page.reload()
                expect(page.get_by_role("button", name="Cancel run")).to_be_visible()
                page.goto(f"{base}/workspace?run={other}")
                expect(page.get_by_text("Behavioral verification complete:")).to_be_visible()
                expect(page.get_by_role("button", name="Cancel run")).to_have_count(0)
                page.goto(f"{base}/workspace?run={run}")
                expect(page.get_by_text("Behavioral verification complete:")).to_be_visible(timeout=slow)
                state["run"] = run
                return "progress survived a reload; the other run kept its own state"

            def restart_while_running():
                nonlocal backend
                run = create_run("acctpost")
                started(run)
                quiet[0] = True
                backend.kill()
                backend.wait(20)
                backend = start_backend()
                wait_for(f"http://127.0.0.1:{API}/api/health")
                after = api(f"/api/runs/{run}")
                assert after["status"] == "failed", after["status"]
                page.reload()
                expect(page.get_by_text("Interrupted by a backend restart").first).to_be_visible()
                state["run"] = run
                open_review()
                expect(accept()).to_be_disabled()
                quiet[0] = False
                return "the interrupted run is failed, explained and cannot be accepted"

            def backend_down():
                nonlocal backend
                quiet[0] = True
                backend.terminate()
                backend.wait(20)
                expect(page.get_by_text("The backend cannot be reached.").first).to_be_visible(timeout=30000)
                backend = start_backend()
                wait_for(f"http://127.0.0.1:{API}/api/health")
                expect(page.get_by_text("The backend cannot be reached.")).to_have_count(0, timeout=30000)
                quiet[0] = False
                return "shown while down, cleared on recovery"

            for name, action in [
                    ("import banking repository", import_repository), ("conversion without a key", no_translator),
                    ("verify ACCTPOST with mutation testing", first_verification), ("browser refresh", refresh),
                    ("approve", approve), ("export evidence", export),
                    ("re-verify then re-approve", reverify_needs_new_approval),
                    ("409 on a stale screen", stale_screen_conflict), ("edit invalidates approval", edit_invalidates),
                    ("defective candidate", defect), ("verify INTPOST and test proposals", second_program),
                    ("switch projects and runs", switching), ("reject", reject), ("views and menus", views_and_menus),
                    ("refresh and switch while running", refresh_and_switch_while_running),
                    ("restart while running", restart_while_running), ("backend outage", backend_down)]:
                check(name, action)
            browser.close()
    finally:
        backend.terminate()
        web.terminate()
    unique = list(dict.fromkeys(problems))
    failed = [r for r in results if r[0] == "FAIL"]
    summary = f"{len(results) - len(failed)} passed, {len(failed)} failed, {len(unique)} console/request errors"
    mode = "real Docker"
    if os.environ.get("GITHUB_ACTIONS"):
        lines = [" | ".join(r)[:200] for r in results] + unique[:10]
        print(f"::notice title=studio browser ({mode})::{summary}%0A" + "%0A".join(x.replace("%", "%25") for x in lines))
    print(f"RESULT ({mode}): {summary}")
    for line in unique[:20]:
        print("  ", line)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
