import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HANDOFF = ROOT / ".integration" / "evaluation-handoff"
INPUT_DIR = ROOT / ".integration" / "evaluation-inputs"
INPUT_DIR.mkdir(parents=True, exist_ok=True)

DEFECTS = [
    f"defect_{i:02d}_{name}.py"
    for i, name in [
        (1, "penalty_boundary"),
        (2, "penalty_amount"),
        (3, "interest_calculation"),
        (4, "rounding"),
        (5, "validation"),
        (6, "skipped_records"),
    ]
]

def run(image, command, cobol=False):
    args = [
        "docker", "run", "--rm", "--network", "none",
        "--mount", f"type=bind,source={ROOT},target=/workspace,readonly",
    ]
    if cobol:
        args += ["--tmpfs", "/tmp:rw,exec,nosuid,size=64m"]
    args += [image, "sh", "-c", command]
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=90)
        return p.returncode, p.stdout, p.stderr, None
    except Exception as e:
        return None, "", "", str(e)

def parse(stdout):
    found = {}
    errors = []
    for line in stdout.splitlines():
        if line.startswith("RESULT|"):
            f = line.split("|")
            if len(f) != 6 or not f[1] or f[1] in found:
                errors.append(line)
            else:
                found[f[1]] = line
    return found, errors

report = {
    "method": "Exact RESULT lines compared by test ID; prompts and batch summaries excluded.",
    "images": ["verishift-cobol:latest", "verishift-python:latest"],
    "suites": {}
}

for suite_name in ("initial_suite.json", "strengthened_suite.json"):
    cases = json.loads((HANDOFF / suite_name).read_text(encoding="utf-8-sig"))
    records = []
    for case in cases:
        records.extend(
            line for line in case["stdin"].splitlines()
            if line.strip() and line.strip() != "END"
        )

    input_name = suite_name.replace(".json", ".txt")
    input_path = INPUT_DIR / input_name
    input_path.write_text("\n".join(records) + "\nEND\n", encoding="utf-8")
    docker_input = f"/workspace/.integration/evaluation-inputs/{input_name}"

    print(f"\n===== {suite_name}: {len(cases)} cases =====")
    cobol_cmd = (
        "cobc -x -free -o /tmp/loan_processing "
        "/workspace/samples/loan_processing.cob && "
        f"timeout 30s /tmp/loan_processing < {docker_input}"
    )
    rc, out, err, error = run("verishift-cobol:latest", cobol_cmd, True)
    expected, bad = parse(out)

    if error or rc != 0 or bad:
        print("ORACLE EXECUTION ERROR:", error or err or bad)
        raise SystemExit(2)

    missing = [c["id"] for c in cases if c["id"] not in expected]
    if missing:
        print("ORACLE MISSING RESULTS:", missing)
        print(out)
        raise SystemExit(2)

    suite = {"case_count": len(cases), "defects": {}}
    detected = survived = execution_errors = 0

    for defect in DEFECTS:
        cmd = f"python /workspace/evaluation/heldout_defects/{defect} < {docker_input}"
        mrc, mout, merr, merror = run("verishift-python:latest", cmd)
        actual, malformed = parse(mout)
        differences = []

        if merror or mrc != 0 or malformed:
            status = "EXECUTION_ERROR"
            execution_errors += 1
        else:
            for case in cases:
                tid = case["id"]
                if tid not in actual:
                    differences.append({"test_id": tid, "reason": "missing result"})
                elif actual[tid] != expected[tid]:
                    differences.append({
                        "test_id": tid,
                        "expected": expected[tid],
                        "actual": actual[tid],
                    })

            if differences:
                status = "DETECTED"
                detected += 1
            else:
                status = "SURVIVED"
                survived += 1

        suite["defects"][defect] = {
            "status": status,
            "differences": differences,
            "error": merror or (merr if status == "EXECUTION_ERROR" else ""),
        }
        print(defect, status)

    total = detected + survived
    suite["detected"] = detected
    suite["survived"] = survived
    suite["execution_errors"] = execution_errors
    suite["detection_rate_percent"] = round(100 * detected / total, 2) if total else None
    report["suites"][suite_name] = suite
    print(f"SUMMARY: detected={detected}, survived={survived}, errors={execution_errors}, rate={suite['detection_rate_percent']}%")

output = ROOT / "evaluation" / "independent_docker_results.json"
output.write_text(json.dumps(report, indent=2), encoding="utf-8")
print("\nSaved:", output)
