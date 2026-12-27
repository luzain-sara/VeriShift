"""Run the banking repository (samples/banking) through the real backend. Real Docker only; no AI calls.

    python tools/banking_validation.py [--stand-in] [--report out.json] [--db path]

The Python candidates are the hand-written ones in samples/banking/candidates: the Engine's Gemini
translation is NOT exercised. The Gemini client fails on any call, so nothing here depends on a model.
Approvals are recorded by this script and are not a human review. --stand-in deploys to the local
stand-in z/OSMF (zowe-adapter/test/stack.js, needs `npm ci` there); that is not a mainframe.
Exit 0: every expectation held. 1: one did not. 2: Docker is unavailable."""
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
    client = SimpleNamespace(models=SimpleNamespace(generate_content=no_ai))
    pipeline_runtime.GoogleGeminiGateway = lambda **kw: GoogleGeminiGateway(model="no-model", client=client, attempts=1)

    report = {"candidates": "hand-written, not Engine translations", "model_calls": "disabled", "programs": []}
    problems, stack = [], None

    def expect(condition, message):
        if not condition:
            problems.append(message)

    try:
        if args.stand_in:
            stack = subprocess.Popen([shutil.which("node"), "test/stack.js"], cwd=ROOT / "zowe-adapter",
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                     env=os.environ | {"ZOWE_ADAPTER_TOKEN": TOKEN})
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

            def verify(name, module, source, cases):
                run = api.post("/api/runs", json={"name": name, "project_id": project, "snapshot_id": snapshot["id"],
                                                  "module_path": module, "python_source": source,
                                                  "test_cases": cases}).json()
                deadline = time.monotonic() + 900
                while run["status"] not in ("completed", "failed") and time.monotonic() < deadline:
                    time.sleep(1)
                    run = api.get(f"/api/runs/{run['id']}").json()
                return run, api.get(f"/api/runs/{run['id']}/evidence").json()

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
                    "expected_candidate_sha256": bad["candidate_sha256"]})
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
                    "expected_candidate_sha256": view["candidate_sha256"]})
                entry["approval_status"] = review.status_code
                expect(review.status_code == 201, f"{stem}: approval refused: {review.text[:300]}")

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
                report["programs"].append(entry)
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
                f"approval={e['approval_status']} stand_in={e.get('stand_in_deployment', {}).get('status', 'not run')} "
                f"failures={json.dumps(e.get('failures', []))[:900]}")
        print(f"::notice title=banking {e['module']}::{line}" if os.environ.get("GITHUB_ACTIONS") else line)
    for problem in problems:
        print(f"::error title=banking::{problem}" if os.environ.get("GITHUB_ACTIONS") else f"FAIL: {problem}")
    print("RESULT:", "PASS" if report["passed"] else "FAIL")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
