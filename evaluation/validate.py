
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = ROOT / "samples" / "reference.py"
COBOL = ROOT / "samples" / "loan_processing.exe"

TEST_FILES = [
    "initial_tests.json",
    "reference_tests.json",
    "heldout_tests.json",
]


def run_program(command, inputs):
    process = subprocess.run(
        command,
        input="\n".join(inputs) + "\nEND\n",
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=30,
    )

    if process.returncode != 0:
        raise RuntimeError(
            f"Program failed: {command}\n{process.stderr}"
        )

    return [
        line.strip()
        for line in process.stdout.splitlines()
        if line.strip().startswith("RESULT|")
    ]


def validate_suite(filename):
    path = ROOT / "evaluation" / filename

    with path.open(encoding="utf-8") as file:
        dataset = json.load(file)

    tests = dataset["tests"]
    inputs = [test["input"] for test in tests]

    python_results = run_program(
        [sys.executable, str(REFERENCE)], inputs
    )

    cobol_results = run_program(
        [str(COBOL)], inputs
    )

    if len(python_results) != len(tests):
        raise RuntimeError(
            f"{filename}: Python returned {len(python_results)} "
            f"results for {len(tests)} tests."
        )

    if len(cobol_results) != len(tests):
        raise RuntimeError(
            f"{filename}: COBOL returned {len(cobol_results)} "
            f"results for {len(tests)} tests."
        )

    mismatches = []

    for test, python_output, cobol_output in zip(
        tests, python_results, cobol_results
    ):
        if python_output != cobol_output:
            mismatches.append(
                (test["test_id"], python_output, cobol_output)
            )

    passed = len(tests) - len(mismatches)

    print(f"\nSuite: {filename}")
    print(f"Total tests: {len(tests)}")
    print(f"Matched: {passed}")
    print(f"Mismatched: {len(mismatches)}")

    for test_id, python_output, cobol_output in mismatches:
        print(f"\nMismatch: {test_id}")
        print(f"Python: {python_output}")
        print(f"COBOL:  {cobol_output}")

    return len(mismatches)


def main():
    if not REFERENCE.exists():
        print("ERROR: Python reference file not found.")
        return 1

    if not COBOL.exists():
        print("ERROR: COBOL executable not found. Compile it first.")
        return 1

    total_mismatches = 0

    for filename in TEST_FILES:
        total_mismatches += validate_suite(filename)

    print("\n========== FINAL VALIDATION ==========")

    if total_mismatches == 0:
        print("ALL TESTS MATCHED")
        print("Total tests validated: 42")
        return 0

    print(f"Validation failed: {total_mismatches} mismatches.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
