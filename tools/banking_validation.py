"""Run the banking repository (samples/banking) through the real backend. Real Docker only.

    python tools/banking_validation.py [--stand-in] [--gemini] [--report out.json] [--db path]

By default no model is called (the Gemini client fails on any call) and the Python candidates are the
hand-written ones in samples/banking/candidates. --gemini also has the Engine translate each program
with Gemini (needs GEMINI_API_KEY and GEMINI_MODEL), saves the candidate exactly as generated in
--out, and asks for one repair if it differs from the COBOL. The three are reported separately.
Approvals are recorded by this script and are not a human review. --stand-in deploys to the local
stand-in z/OSMF (zowe-adapter/test/stack.js, needs `npm ci` there); that is not a mainframe.
Exit 0: every expectation held (with --gemini: every final generated candidate is verified).
1: one did not. 2: Docker or the Gemini configuration is unavailable."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "samples" / "banking"
TOKEN = "banking-validation-service-token"
APPROVER = "banking_validation.py (scripted, not a human review)"
PROGRAMS = (("ACCTPOST.cbl", "acctpost"), ("INTPOST.cbl", "intpost"))
# one deliberate semantic defect per program, which verification must catch
DEFECTS = {"acctpost": ('amount > Decimal("500.00")', 'amount >= Decimal("500.00")'),
           "intpost": ("rounding=ROUND_HALF_UP", "rounding=ROUND_DOWN")}


def no_ai(**_):
    raise RuntimeError("this validation makes no model calls")


def main() -> int:
    args = argparse.ArgumentParser()
    args.add_argument("--stand-in", action="store_true")
    args.add_argument("--report", default="banking-report.json")
    args.add_argument("--db", default="")
    args.add_argument("--gemini", action="store_true")
    args.add_argument("--out", default="banking-generated")
    args = args.parse_args()
    work = tempfile.mkdtemp(prefix="vs-banking-")
    os.environ["VERISHIFT_DB_PATH"] = args.db or str(Path(work) / "banking.db")
    sys.path.insert(0, str(ROOT / "backend"))
    from fastapi.testclient import TestClient
    from pydantic import SecretStr
    from app import pipeline_runtime
    from app.config import settings
    from app.executor import sandbox
    from app.main import app
    from app.pipeline.intelligence import GoogleGeminiGateway

    available, why = sandbox.docker_available()
    if not available:
        print(f"NOT RUN: real Docker is required ({why}).")
        return 2
    if args.gemini:
        if not (os.environ.get("GEMINI_API_KEY") and os.environ.get("GEMINI_MODEL")):
            print("NOT RUN: set GEMINI_API_KEY and GEMINI_MODEL.")
            return 2
        for name, value in (("REQUEST_SECONDS", "60"), ("MAX_API_CALLS", "20"), ("MAX_TOKENS", "200000"),
                            ("MAX_EXECUTIONS", "1500"), ("WALL_SECONDS", "900")):
            os.environ.setdefault(f"VERISHIFT_{name}", value)
    else:
        client = SimpleNamespace(models=SimpleNamespace(generate_content=no_ai))
        pipeline_runtime.GoogleGeminiGateway = lambda **kw: GoogleGeminiGateway(model="no-model", client=client,
                                                                                attempts=1)

    report = {"candidates": "programs: hand-written reference. generated: Engine Gemini translations",
              "model": os.environ.get("GEMINI_MODEL") if args.gemini else "no model calls",
              "programs": [], "generated": []}
    problems, stack = [], None

    def expect(condition, message):
        if not condition:
            problems.append(message)

    try:
        if args.stand_in:
            stack = subprocess.Popen([shutil.which("node"), "test/stack.js"], cwd=ROOT / "zowe-adapter",
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                     env={k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
                                     | {"ZOWE_ADAPTER_TOKEN": TOKEN})
            settings.mainframe_provider = "zowe"
            settings.zowe_adapter_url = f"http://127.0.0.1:{int(stack.stdout.readline())}"
            settings.zowe_adapter_token = SecretStr(TOKEN)
            settings.zosmf_allowed_datasets = ["IBMUSER.DEMO.**"]
        with TestClient(app, base_url="http://localhost") as api:
            project = api.post("/api/projects", json={"name": "banking"}).json()["id"]
            files = [{"path": p.relative_to(BANK).as_posix(), "content": p.read_text(encoding="utf-8")}
                     for p in sorted(BANK.rglob("*")) if p.suffix in (".cbl", ".cpy")]
            snapshot = api.post(f"/api/projects/{project}/import", json={"files": files}).json()["snapshot"]
            report["snapshot"] = {"digest": snapshot["digest"], "files": snapshot["file_count"]}
            edges = api.get(f"/api/projects/{project}/graph").json()
            report["graph"] = {k: edges[k] for k in ("order", "order_complete", "cycles") if k in edges}

            def wait(run):
                deadline = time.monotonic() + 1200
                while run["status"] not in ("completed", "failed") and time.monotonic() < deadline:
                    time.sleep(1)
                    run = api.get(f"/api/runs/{run['id']}").json()
                return run, api.get(f"/api/runs/{run['id']}/evidence").json()

            def verify(name, module, source, cases):
                body = {"name": name, "project_id": project, "snapshot_id": snapshot["id"],
                        "module_path": module, "test_cases": cases}
                if source is not None:  # without it, the Engine translates the COBOL
                    body["python_source"] = source
                return wait(api.post("/api/runs", json=body).json())

            def record(kind, stem, run, view):
                """One generated (or repaired) candidate, saved byte for byte, with what was observed."""
                exported = api.get(f"/api/runs/{run['id']}/export")
                exported.raise_for_status()
                document = exported.json()
                if document["evidence_view"]["trust"] != view["trust"] or (
                    document["evidence_view"]["candidate_sha256"] != view["candidate_sha256"]
                ):
                    raise RuntimeError(f"{stem}: candidate evidence changed during export")
                output = Path(args.out)
                output.mkdir(parents=True, exist_ok=True)
                evidence_file = output / f"{stem}.{kind}.evidence.json"
                evidence_file.write_bytes(exported.content)
                source = run.get("python_source")
                if source:
                    (output / f"{stem}.{kind}.py").write_bytes(source.encode("utf-8"))
                execution, mutation, evidence = view["execution"], view["mutation"] or {}, view["evidence"] or {}
                cases_view = (view["verification"] or {}).get("cases", [])
                return {"program": stem, "kind": kind, "candidate_sha256": view["candidate_sha256"],
                        "evidence_file": evidence_file.name,
                        "status": run["status"], "progress": run.get("progress"),
                        "rules": len(run.get("business_rules") or []),
                        "verification_state": view["acceptance"]["verification_state"],
                        "execution": {k: execution.get(k) for k in
                                      ("status", "coverage", "cases_total", "cases_executed", "verification")},
                        "mutation": {k: mutation.get(k) for k in ("total", "killed", "survived", "invalid")},
                        "generated_tests": sum(bool(t["accepted"]) for t in evidence.get("generated_tests", [])),
                        "limitations": evidence.get("limitations", []),
                        "failures": [{"id": c["test_case_id"], "verdict": c["verdict"], "diffs": c["diffs"][:3],
                                      "stderr": c["python"]["stderr"][-300:]}
                                     for c in cases_view if c["verdict"] != "match"][:5]}

            def translate(stem, module, cases):
                run, view = verify(f"{stem}-gemini", module, None, cases)
                results = [record("gemini", stem, run, view)]
                if results[0]["verification_state"] == "failed":
                    expected = {"expected_candidate_sha256": view["candidate_sha256"]}
                    proposal = api.post(f"/api/runs/{run['id']}/repair-proposals", json=expected)
                    applied = proposal.status_code == 201 and api.post(
                        f"/api/runs/{run['id']}/repair-proposals/{proposal.json()['id']}/apply",
                        json=expected | {"editor": APPROVER})
                    if applied and applied.status_code < 300:
                        time.sleep(2)
                        results.append(record("repaired", stem, *wait(api.get(f"/api/runs/{run['id']}").json())))
                    else:
                        results[0]["repair"] = (applied or proposal).text[:600]
                return results

            for module, stem in PROGRAMS:
                source = (BANK / "candidates" / f"{stem}.py").read_text(encoding="utf-8")
                cases = json.loads((BANK / "suites" / f"{stem}.json").read_text(encoding="utf-8"))
                rules = api.get(f"/api/projects/{project}/rules", params={"module_path": module}).json()
                run, view = verify(stem, module, source, cases)
                execution, mutation = view["execution"], view["mutation"] or {}
                entry = {"module": module, "rules_extracted": len(rules["rules"]), "status": run["status"],
                         "execution": {k: execution.get(k) for k in
                                       ("status", "coverage", "cases_total", "cases_executed", "verification",
                                        "failing_cases")},
                         "mutation": {k: mutation.get(k) for k in ("total", "killed", "survived", "invalid")},
                         "limitations": (view["evidence"] or {}).get("limitations", []),
                         "candidate_sha256": view["candidate_sha256"]}
                results = execution.get("verification") or {}
                expect(execution["status"] == "real_sandbox" and execution["coverage"] == "complete",
                       f"{stem}: not completely executed in the real sandbox")
                expect(results.get("matched") == results.get("total"), f"{stem}: {results}")
                if results.get("mismatched") or results.get("errored"):
                    cases_view = view["verification"]["cases"]
                    entry["failures"] = [{"id": c["test_case_id"], "verdict": c["verdict"], "diffs": c["diffs"][:3],
                                          "cobol_stderr": c["cobol"]["stderr"][:400]}
                                         for c in cases_view if c["verdict"] != "match"][:5]

                before, after = DEFECTS[stem]
                _, bad = verify(f"{stem}-defect", module, source.replace(before, after), cases)
                bad_results = bad["execution"].get("verification") or {}
                refused = api.post(f"/api/runs/{bad['run_id']}/reviews", json={
                    "reviewer": APPROVER, "decision": "approve",
                    "expected_candidate_sha256": bad["candidate_sha256"],
                    "expected_evidence_revision": bad["trust"]["evidence_revision"]})
                entry["seeded_defect"] = {"mismatched": bad_results.get("mismatched"),
                                          "approval_status": refused.status_code}
                if args.stand_in:  # a person may approve a mismatching run; it still must not deploy
                    blocked = api.post(f"/api/runs/{bad['run_id']}/deployments", json={
                        "expected_candidate_sha256": bad["candidate_sha256"], "requested_by": APPROVER})
                    entry["seeded_defect"]["deployment_status"] = blocked.status_code
                    expect(blocked.status_code == 409, f"{stem}: the defective candidate was not refused deployment")
                expect(bool(bad_results.get("mismatched")), f"{stem}: the seeded defect was not detected")

                review = api.post(f"/api/runs/{run['id']}/reviews", json={
                    "reviewer": APPROVER, "decision": "approve",
                    "expected_candidate_sha256": view["candidate_sha256"],
                    "expected_evidence_revision": view["trust"]["evidence_revision"]})
                entry["approval_status"] = review.status_code
                expect(review.status_code == 201, f"{stem}: approval refused: {review.text[:300]}")

                # re-verify, then edit: each needs a new approval of the new evidence
                def evidence():
                    return api.get(f"/api/runs/{run['id']}/evidence").json()

                def approve(seen):
                    return api.post(f"/api/runs/{run['id']}/reviews", json={
                        "reviewer": APPROVER, "decision": "approve",
                        "expected_candidate_sha256": seen["candidate_sha256"],
                        "expected_evidence_revision": seen["trust"]["evidence_revision"]})

                def settled():
                    return wait(api.get(f"/api/runs/{run['id']}").json())[1]

                flow = entry["flow"] = {"first_verified": evidence()["acceptance"]["verified_acceptance"]}
                old = view
                flow["reverify"] = api.post(f"/api/runs/{run['id']}/reverify", json={
                    "expected_candidate_sha256": old["candidate_sha256"]}).status_code
                view = settled()
                flow["revision_changed"] = view["trust"]["evidence_revision"] != old["trust"]["evidence_revision"]
                flow["old_revision"] = approve(old).status_code
                flow["kept_after_reverify"] = view["acceptance"]["verified_acceptance"]
                flow["new_revision"] = approve(view).status_code
                old = view
                flow["edit"] = api.post(f"/api/runs/{run['id']}/candidate", json={
                    "python_source": source + "\n# reviewed edit\n", "editor": APPROVER}).status_code
                view = settled()
                flow["kept_after_edit"] = view["acceptance"]["verified_acceptance"]
                flow["stale_candidate"] = approve(old).status_code
                if args.stand_in:
                    flow["unapproved_deploy"] = api.post(f"/api/runs/{run['id']}/deployments", json={
                        "expected_candidate_sha256": view["candidate_sha256"], "requested_by": APPROVER}).status_code
                    expect(flow["unapproved_deploy"] == 409, f"{stem}: an unapproved edit was planned")
                review = approve(view)
                flow["edited_approve"] = review.status_code
                flow["final_verified"] = evidence()["acceptance"]["verified_acceptance"]
                expect(flow["first_verified"] and flow["revision_changed"] and flow["final_verified"]
                       and not flow["kept_after_reverify"] and not flow["kept_after_edit"]
                       and flow["old_revision"] == 409 and flow["stale_candidate"] == 409
                       and flow["new_revision"] == 201, f"{stem}: re-verification flow: {flow}")
                expect(refused.status_code == 409, f"{stem}: the defective candidate was approved")

                if args.stand_in and review.status_code == 201:
                    body = {"expected_candidate_sha256": view["candidate_sha256"]}
                    planned = api.post(f"/api/runs/{run['id']}/deployments", json=body | {"requested_by": APPROVER})
                    if planned.status_code == 201:
                        done = api.post(f"/api/deployments/{planned.json()['id']}/approve",
                                        json=body | {"approver": APPROVER, "confirm": True}).json()
                        entry["stand_in_deployment"] = {k: done.get(k) for k in
                                                        ("status", "environment", "integrity", "files", "directory")}
                    else:
                        entry["stand_in_deployment"] = {"refused": planned.json()}
                    expect(entry["stand_in_deployment"].get("status") == "deployed", f"{stem}: stand-in deployment")
                    expect([f["sha256"] for f in entry["stand_in_deployment"].get("files") or []]
                           == [view["candidate_sha256"]], f"{stem}: the approved candidate was not what deployed")
                report["programs"].append(entry)
                if args.gemini:
                    results = translate(stem, module, cases)
                    report["generated"] += results
                    expect(results[-1]["verification_state"] == "verified",
                           f"{stem}: the generated candidate is {results[-1]['verification_state']}")
    finally:
        if stack:
            stack.kill()
            stack.wait(10)
        report["problems"] = problems
        report["passed"] = not problems and len(report["programs"]) == len(PROGRAMS)
        Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")

    for e in report["programs"]:
        line = (f"{e['module']}: rules={e['rules_extracted']} verification={e['execution']['verification']} "
                f"execution={e['execution']['status']} mutation={e['mutation']} defect={e['seeded_defect']} "
                f"approval={e['approval_status']} flow={e.get('flow')} "
                f"stand_in={e.get('stand_in_deployment', {}).get('status', 'not run')} "
                f"failures={json.dumps(e.get('failures', []))[:900]}")
        print(f"::notice title=banking {e['module']}::{line}" if os.environ.get("GITHUB_ACTIONS") else line)
    for e in report["generated"]:
        line = json.dumps({k: v for k, v in e.items() if k != "limitations"}) + \
            " limitations=" + json.dumps(e["limitations"])[:1500]
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::notice title={e['kind']} {e['program']}::{line}")
        else:
            print(line)
    for problem in problems:
        print(f"::error title=banking::{problem}" if os.environ.get("GITHUB_ACTIONS") else f"FAIL: {problem}")
    print("RESULT:", "PASS" if report["passed"] else "FAIL")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
