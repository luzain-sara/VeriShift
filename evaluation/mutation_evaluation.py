
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFECT_DIR = ROOT / "evaluation" / "heldout_defects"

TEST_FILES = [
    "initial_tests.json",
    "reference_tests.json",
    "heldout_tests.json",
]


def run_program(script, inputs):
    result = subprocess.run(
        [sys.executable, str(script)],
        input="\n".join(inputs) + "\nEND\n",
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=30,
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr)

    return [
        line.strip()
        for line in result.stdout.splitlines()
        if line.startswith("RESULT|")
    ]


def main():
    catalog_path = DEFECT_DIR / "defect_catalog.json"

    with catalog_path.open(encoding="utf-8") as file:
        catalog = json.load(file)

    total_detected = 0
    total_defects = len(catalog["defects"])

    for defect in catalog["defects"]:
        script = DEFECT_DIR / defect["file"]
        detected_by = []

        for test_file in TEST_FILES:
            with (ROOT / "evaluation" / test_file).open(
                encoding="utf-8"
            ) as file:
                tests = json.load(file)["tests"]

            inputs = [test["input"] for test in tests]

            correct = run_program(
                ROOT / "samples" / "reference.py", inputs
            )
            defective = run_program(script, inputs)

            if correct != defective:
                detected_by.append(test_file)

        status = "DETECTED" if detected_by else "SURVIVED"

        if detected_by:
            total_detected += 1

        print(f"\n{defect['defect_id']}: {status}")
        print(f"Mutation: {defect['mutation']}")
        print(f"Detected by: {detected_by or 'None'}")

    print("\n========== MUTATION SUMMARY ==========")
    print(f"Total seeded defects: {total_defects}")
    print(f"Detected defects: {total_detected}")
    print(f"Survived defects: {total_defects - total_detected}")

    if total_defects:
        rate = total_detected / total_defects * 100
        print(f"Detection rate: {rate:.2f}%")

    print("\nNote: Detection means at least one test output differs.")


if __name__ == "__main__":
    main()
