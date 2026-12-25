"""Real-integration check for a project run, over HTTP against a running backend.

Imports the .cbl and .cpy files of a folder (default samples/v2/loan_project), creates a run with
a test suite (default: the initial loan suite), waits, and prints what the backend recorded. Exits 0
only for a completed run with real (docker) evidence and no mismatch or execution error, 1 for any
other result, 2 when no run could be carried out. Nothing is simulated here.

    python tools/v2_project_run.py [--base http://localhost:8000] [--timeout 900] [--export run.json]
    python tools/v2_project_run.py --source evaluation/v2/programs/settlement --module program.cbl \
        --suite evaluation/v2/programs/settlement/initial_suite.json --export settlement.json
"""
import argparse
import json
import os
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
    parser.add_argument("--source", type=Path, default=SAMPLE, help="folder whose .cbl/.cpy files are imported")
    parser.add_argument("--module", default="LOANMAIN.cbl")
    parser.add_argument("--suite", type=Path, default=SUITE, help="JSON list of test cases")
    parser.add_argument("--export", type=Path, help="save the run export here")
    args = parser.parse_args()
    token = os.environ.get("VERISHIFT_API_TOKEN")
    # Only COBOL sources are uploaded: an evaluation program folder also holds defects and held-out cases.
    files = [{"path": p.relative_to(args.source).as_posix(), "content": p.read_text(encoding="utf-8-sig")}
             for p in sorted(args.source.rglob("*")) if p.suffix.lower() in (".cbl", ".cpy")]
    cases = json.loads(args.suite.read_text(encoding="utf-8-sig"))  # already TestCase objects

    def call(method, path, body=None):
        headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {})
        request = urllib.request.Request(args.base + path, method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode("utf-8"))
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise SystemExit(f"{method} {path} -> {error.code}: {error.read().decode('utf-8', 'replace')}")

    print("health:", call("GET", "/api/health"))
    project = call("POST", "/api/projects", {"name": "v2 integration check"})["id"]
    snapshot = call("POST", f"/api/projects/{project}/import", {"files": files})["snapshot"]["id"]
    run = call("POST", "/api/runs", {"name": "v2 integration check", "project_id": project,
                                     "snapshot_id": snapshot, "module_path": args.module, "test_cases": cases})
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
    if args.export:
        args.export.parent.mkdir(parents=True, exist_ok=True)
        args.export.write_text(json.dumps(export, indent=2) + "\n", encoding="utf-8")
        print("export saved to", args.export)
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
