"""Real-integration check for a project run, over HTTP against a running backend.

Imports samples/v2/loan_project, creates a run with the initial loan suite, waits, and prints
what the backend recorded. Exits 0 only for a completed run with real (docker) evidence and no
mismatch or execution error. Nothing is simulated here.

    python tools/v2_project_run.py [--base http://localhost:8000] [--timeout 900]
"""
import argparse
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "v2" / "loan_project"
SUITE = ROOT / "frontend" / "src" / "samples" / "loan_processing_initial_suite.json"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    parser.add_argument("--timeout", type=float, default=900)
    args = parser.parse_args()

    def call(method, path, body=None):
        request = urllib.request.Request(args.base + path, method=method,
                                         data=None if body is None else json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise SystemExit(f"{method} {path} -> {error.code}: {error.read().decode('utf-8', 'replace')}")

    print("health:", call("GET", "/api/health"))
    project = call("POST", "/api/projects", {"name": "v2 integration check"})["id"]
    files = [{"path": p.relative_to(SAMPLE).as_posix(), "content": p.read_text(encoding="utf-8")}
             for p in sorted(SAMPLE.rglob("*")) if p.is_file()]
    snapshot = call("POST", f"/api/projects/{project}/import", {"files": files})["snapshot"]["id"]
    cases = json.loads(SUITE.read_text(encoding="utf-8"))  # already TestCase objects
    run = call("POST", "/api/runs", {"name": "v2 integration check", "project_id": project,
                                     "snapshot_id": snapshot, "module_path": "LOANMAIN.cbl", "test_cases": cases})
    print(f"project={project} snapshot={snapshot} run={run['id']}")
    if (run.get("progress") or {}).get("stage") != "queued":
        print("NOT RUN: no verification pipeline is configured on the backend (set GEMINI_MODEL and GEMINI_API_KEY).")
        return 2
    deadline = time.monotonic() + args.timeout
    while run["status"] not in ("completed", "failed"):
        if time.monotonic() > deadline:
            print("TIMED OUT while", run["status"])
            return 2
        time.sleep(3)
        run = call("GET", f"/api/runs/{run['id']}")
    export = call("GET", f"/api/runs/{run['id']}/export")
    execution = export["provenance"]["execution"]
    mutation = (run.get("evidence") or {}).get("mutation")
    print("status:", run["status"], "| progress:", (run.get("progress") or {}).get("message"))
    print("execution:", json.dumps(execution))
    print("mutation:", None if mutation is None else
          {k: mutation[k] for k in ("total", "killed", "survived", "timeout", "invalid", "score")})
    print("limitations:", *export["provenance"]["limitations"], sep="\n  - ")
    counts = execution["verification"]
    # Contracts read from the source must agree with what the original COBOL actually did.
    wrong = []
    print("derived contracts:")
    for rule in export["provenance"]["extraction"]["rules"]:
        for item in rule["contracts"]:
            contract, status = item["contract"], item["verification_status"]
            name = f"{rule['id']} {contract['type']} {contract.get('field') or contract.get('output')}"
            print(f"  - {name}: {status}")
            if status == "reference_contradicts_contract":
                wrong.append(name)
    ok = (run["status"] == "completed" and execution["status"] == "real_sandbox"
          and counts["mismatched"] == counts["errored"] == 0 and not wrong)
    print("RESULT:", "PASS" if ok else "NOT PASSED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
