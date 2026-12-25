"""Live repair, before and after, over HTTP against a running backend with Gemini and Docker.

Creates a run whose candidate is samples/reference.py with one seeded defect (the penalty threshold
is 90 days instead of 30), waits for verification, asks for a repair, shows it, applies it after you
confirm, waits for reverification and prints the recorded counts. Nothing is simulated here.

Exit 0 only when real (docker) evidence shows mismatches before and none after. Exit 1 when the
result is anything else, 2 when the check could not be carried out.

    python tools/v2_live_repair.py [--base http://localhost:8000] [--timeout 900] [--yes]
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
COBOL = ROOT / "samples" / "loan_processing.cob"
PYTHON = ROOT / "samples" / "reference.py"
SUITE = ROOT / "frontend" / "src" / "samples" / "loan_processing_initial_suite.json"
CORRECT, SEEDED = "if days > 30:", "if days > 90:"
EDITOR = "v2-live-repair-script"


def seeded_candidate() -> str:
    source = PYTHON.read_text(encoding="utf-8")
    if source.count(CORRECT) != 1:
        raise SystemExit(f"samples/reference.py no longer contains exactly one {CORRECT!r}")
    return source.replace(CORRECT, SEEDED)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    parser.add_argument("--timeout", type=float, default=900)
    parser.add_argument("--yes", action="store_true", help="apply the proposal without asking")
    args = parser.parse_args()
    token = os.environ.get("VERISHIFT_API_TOKEN")

    def call(method, path, body=None):
        headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {})
        request = urllib.request.Request(args.base + path, method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode("utf-8"))
        try:
            with urllib.request.urlopen(request, timeout=args.timeout) as response:  # repair answers late
                return json.load(response)
        except urllib.error.HTTPError as error:
            print(f"{method} {path} -> {error.code}: {error.read().decode('utf-8', 'replace')}")
            raise SystemExit(2)

    def wait(run_id):
        deadline = time.monotonic() + args.timeout
        while True:
            run = call("GET", f"/api/runs/{run_id}")
            if run["status"] in ("completed", "failed"):
                return run
            if time.monotonic() > deadline:
                print("TIMED OUT while", run["status"])
                raise SystemExit(2)
            time.sleep(3)

    def execution(run_id):
        export = call("GET", f"/api/runs/{run_id}/export")
        return export["provenance"]["execution"]

    candidate = seeded_candidate()
    run = call("POST", "/api/runs", {
        "name": "v2 live repair check", "cobol_source": COBOL.read_text(encoding="utf-8"),
        "python_source": candidate, "test_cases": json.loads(SUITE.read_text(encoding="utf-8"))})
    run_id = run["id"]
    print(f"run={run_id}")
    if (run.get("progress") or {}).get("stage") != "queued":
        print("NOT RUN: no verification pipeline is configured on the backend (set GEMINI_MODEL and GEMINI_API_KEY).")
        return 2
    run = wait(run_id)
    before = execution(run_id)
    print("before:", run["status"], json.dumps(before))
    if before["status"] != "real_sandbox" or not before["verification"]["mismatched"]:
        print("RESULT: NOT PASSED (no real evidence of the seeded defect, so there is nothing to repair)")
        return 1

    expected = hashlib.sha256(run["python_source"].encode("utf-8")).hexdigest()
    proposal = call("POST", f"/api/runs/{run_id}/repair-proposals", {"expected_candidate_sha256": expected})
    print(f"proposal={proposal['id']} status={proposal['status']} model={proposal.get('model')}")
    print("reason:", proposal.get("reason"))
    print(proposal.get("diff") or "(no diff)")
    if proposal["status"] != "proposed":
        print("RESULT: NOT PASSED (no open proposal)")
        return 1
    if not args.yes and input("Apply this proposal? [y/N] ").strip().lower() != "y":
        print("Not applied. The proposal stays open on the run.")
        return 2
    applied = call("POST", f"/api/runs/{run_id}/repair-proposals/{proposal['id']}/apply",
                   {"editor": EDITOR, "expected_candidate_sha256": expected, "comment": "live repair check"})
    print("reverification:", applied["reverification"])
    if applied["reverification"] != "queued":
        print("NOT RUN: the applied candidate was not queued for reverification")
        return 2
    run = wait(run_id)
    after = execution(run_id)
    recorded = next(p for p in call("GET", f"/api/runs/{run_id}/repair-proposals") if p["id"] == proposal["id"])
    print("after:", run["status"], json.dumps(after))
    print("recorded on the proposal:", json.dumps({"mismatched_before": recorded.get("mismatched_before"),
                                                   "verification_after": recorded.get("verification_after")}))
    ok = (run["status"] == "completed" and after["status"] == "real_sandbox"
          and after["verification"]["mismatched"] == after["verification"]["errored"] == 0)
    print("RESULT:", "PASS" if ok else "NOT PASSED")
    print("A passing suite does not prove equivalence; the run still needs a human review.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
