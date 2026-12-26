"""Frozen independent benchmark; evaluated programs run only in the existing sandbox.

This harness deliberately projects exact ordered RESULT records for semantic scoring.
Exact full-channel comparisons are also retained, but never mislabeled semantic kills.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.evaluation_evidence import compare_channel, compare_files, overall
from app.executor import sandbox
from app.schemas import ExecResult, ExecStatus, Language, TestCase

DATASET_COMMIT = "02ff526db76ae35a39d14ae0507e21e88ff28864"
SUITE_HASHES = {
    "initial_suite.json": "a2e7ab070568491c10fbe7aa3a9300dfd6a21636f521687e38b6438e4df55457",
    "strengthened_suite.json": "19d929207d1dfb714fe8bf35e4c562460e19e6dc0f229588bebbd88297a5aabf",
}
MAX_EXECUTIONS, MAX_COMPILATIONS, WALL_SECONDS = 256, 4, 900
CASE_TIMEOUT, COMPILE_TIMEOUT = 10, 60
POLICY = {
    "name": "ordered-exact-RESULT-v1",
    "scored": "Ordered RESULT lines including loan ID and every field, stderr and output files; no numeric, whitespace or ordering normalization",
    "unscored_stdout": "Prompt lines, BATCH_COMPLETE and RECORDS_PROCESSED formatting; raw stdout and exact-channel equality retained",
    "errors": "Non-ok status, nonzero exit, truncation, malformed RESULT, compile or infrastructure failure are errors, not semantic detections",
    "unavailable": "Bytes lost in decoding, or a declared output file that neither side wrote, prove neither a match nor a detection",
    "denominator": "All six frozen defects; execution errors and unavailable evidence are never removed from denominator",
    "scope": "Evaluation-only policy; frozen core ComparisonPolicy and historical exact-policy experiment are unchanged",
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value) -> str:
    return sha(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def improvement_points(initial: int, strengthened: int, denominator: int = 6) -> float:
    # Derive from integer counts, not already-rounded percentages.
    return round(100 * (strengthened - initial) / denominator, 4)


def result_lines(stdout: str) -> list[str]:
    """Preserve order, repeated loan IDs and exact fields; never match suite IDs to loan IDs."""
    lines = []
    for line in stdout.splitlines():
        if line.startswith("RESULT"):
            fields = line.split("|")
            if len(fields) != 6 or fields[0] != "RESULT" or not fields[1]:
                raise ValueError("Malformed RESULT record")
            lines.append(line)
    return lines


def comparable(result: ExecResult) -> bool:
    return (result.execution_mode == "docker" and result.status == ExecStatus.ok
            and result.exit_code == 0 and not result.truncated)


def exact_channels(left: ExecResult, right: ExecResult) -> bool:
    return all(getattr(left, key) == getattr(right, key)
               for key in ("status", "exit_code", "stdout", "stderr", "output_files")) and (
        getattr(left, "undecoded_sha256", None) == getattr(right, "undecoded_sha256", None))


def compare_case(expected: ExecResult, actual: ExecResult, declared=()) -> dict:
    if not comparable(expected) or not comparable(actual):
        infrastructure = any(r.status == ExecStatus.infra_error for r in (expected, actual))
        return {"outcome": "infrastructure_error" if infrastructure else "execution_error",
                "reason": "non-ok/non-Docker/nonzero/truncated execution"}
    try:
        want, got = result_lines(expected.stdout), result_lines(actual.stdout)
    except ValueError as error:
        return {"outcome": "execution_error", "reason": str(error)}
    stdout = compare_channel(expected, actual, "stdout", expected.stdout, actual.stdout)
    if stdout != "unavailable":  # RESULT lines are read from text, so only text that kept its bytes
        lossy = any((getattr(r, "undecoded_sha256", None) or {}).get("stdout") for r in (expected, actual))
        if not lossy:
            stdout = "same" if want == got else "different"
        elif stdout == "different":
            stdout = "unavailable"  # the differing bytes may be in unscored prompt lines
    verdict = overall([stdout, compare_channel(expected, actual, "stderr", expected.stderr, actual.stderr),
                       *compare_files(expected, actual, declared).values()])
    outcome = {"same": "matched", "different": "mismatched", "unavailable": "unavailable_evidence"}[verdict]
    return {"outcome": outcome, "expected_result_lines": want,
            "actual_result_lines": got, "exact_channels_equal": exact_channels(expected, actual)}


def load_frozen(folder: Path) -> dict[str, list[TestCase]]:
    suites, raw = {}, {}
    for name, expected in SUITE_HASHES.items():
        raw[name] = json.loads((folder / name).read_text(encoding="utf-8-sig"))
        if canonical(raw[name]) != expected:
            raise ValueError(f"Frozen suite hash mismatch: {name}")
        cases = [TestCase.model_validate(row) for row in raw[name]]
        if len({c.id for c in cases}) != len(cases) or any(not c.id for c in cases):
            raise ValueError("Duplicate or empty test ID")
        if any(c.stdin.splitlines()[-1:] != ["END"] for c in cases):
            raise ValueError("Missing explicit END")
        suites[name.removesuffix("_suite.json")] = cases
    if len(suites["initial"]) != 10 or len(suites["strengthened"]) != 14:
        raise ValueError("Frozen suite counts changed")
    if raw["strengthened_suite.json"][:10] != raw["initial_suite.json"]:
        raise ValueError("Strengthened suite changed original cases")
    return suites


def independent_cases(path: Path) -> list[TestCase]:
    rows = json.loads(path.read_text(encoding="utf-8-sig"))["tests"]
    cases = []
    for row in rows:
        stdin = row["input"]
        if stdin.splitlines()[-1:] != ["END"]:
            stdin = stdin.rstrip("\r\n") + "\nEND\n"
        cases.append(TestCase(id=row["test_id"], stdin=stdin, origin="heldout"))
    if len({c.id for c in cases}) != len(cases):
        raise ValueError("Duplicate independent test ID")
    return cases


def asset_check(manifest: dict) -> dict[str, str]:
    found = {}
    for name, expected in manifest["files"].items():
        path = ROOT / name
        data = path.read_bytes()
        blob = subprocess.check_output(["git", "show", f"{DATASET_COMMIT}:{name}"], cwd=ROOT)
        if data.replace(b"\r\n", b"\n") != blob.replace(b"\r\n", b"\n"):
            raise ValueError(f"Published evaluation asset changed: {name}")
        if sha(blob) != expected["published_blob_sha256"] or sha(path.read_text(encoding="utf-8-sig").encode()) != expected["execution_utf8_lf_sha256"]:
            raise ValueError(f"Manifest asset changed: {name}")
        found[name] = sha(data)
    return found


def inventory() -> dict:
    ids = subprocess.check_output([sandbox.settings.docker_bin, "ps", "-aq", "--no-trunc"], text=True).split()
    folders = sorted(os.path.normcase(os.path.realpath(p)) for p in Path(tempfile.gettempdir()).glob("verishift-*") if p.is_dir())
    return {"container_ids": sorted(ids), "sandbox_temp_directories": folders}


def run(output: Path) -> dict:
    started = time.monotonic()
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((output / "manifest.json").read_text())
    before_hashes = asset_check(manifest)
    suites = load_frozen(output / "inputs")
    suites["reference_dataset"] = independent_cases(ROOT / "evaluation/reference_tests.json")
    suites["heldout_dataset"] = independent_cases(ROOT / "evaluation/heldout_tests.json")
    if [len(suites[k]) for k in ("reference_dataset", "heldout_dataset")] != [20, 12]:
        raise ValueError("Independent dataset counts changed")
    catalog = json.loads((ROOT / "evaluation/heldout_defects/defect_catalog.json").read_text())["defects"]
    if len(catalog) != 6 or len({d["defect_id"] for d in catalog}) != 6:
        raise ValueError("Expected exactly six frozen defects")
    ok, why = sandbox.docker_available()
    if not ok:
        raise RuntimeError(f"Real Docker required: {why}")
    images = []
    for image in (sandbox.settings.cobol_image, sandbox.settings.python_image):
        images += json.loads(subprocess.check_output([sandbox.settings.docker_bin, "image", "inspect", image], text=True))
    before = inventory()
    report = {"schema_version": "1", "status": "running", "started_utc": datetime.now(timezone.utc).isoformat(),
              "release_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
              "dataset_commit": DATASET_COMMIT, "policy": POLICY, "host_python": platform.python_version(),
              "platform": platform.platform(), "docker": why,
              "images": [{"id": image["Id"], "tags": image["RepoTags"]} for image in images],
              "budgets": {"max_case_executions": MAX_EXECUTIONS, "max_cobol_compilations": MAX_COMPILATIONS,
                          "wall_seconds": WALL_SECONDS, "case_timeout_seconds": CASE_TIMEOUT,
                          "compile_timeout_seconds": COMPILE_TIMEOUT, "gemini_requests": 0},
              "case_executions_attempted": 0, "cobol_compilations_attempted": 0,
              "execution_duration_ms_sum": 0, "reference_validation": {}, "suites": {}, "batches": []}
    rawdir = output / "raw"
    rawdir.mkdir(exist_ok=True)
    source = (ROOT / "samples/loan_processing.cob").read_text(encoding="utf-8-sig")
    reference = (ROOT / "samples/reference.py").read_text(encoding="utf-8-sig")

    def execute(label: str, language: Language, program: str, cases: list[TestCase]):
        elapsed = time.monotonic() - started
        # Admit only a batch whose declared worst-case time fits the remaining wall budget.
        worst = len(cases) * CASE_TIMEOUT + (COMPILE_TIMEOUT if language == Language.cobol else 0)
        if elapsed + worst > WALL_SECONDS or report["case_executions_attempted"] + len(cases) > MAX_EXECUTIONS:
            raise RuntimeError("Evaluation execution/wall budget exhausted")
        if language == Language.cobol:
            report["cobol_compilations_attempted"] += 1
            if report["cobol_compilations_attempted"] > MAX_COMPILATIONS:
                raise RuntimeError("Evaluation compilation budget exhausted")
        report["case_executions_attempted"] += len(cases)
        batch = sandbox.run_batch(language, program, cases, case_timeout=CASE_TIMEOUT, compile_timeout=COMPILE_TIMEOUT)
        raw = batch.model_dump(mode="json")
        raw["inputs"] = [c.model_dump(mode="json") for c in cases]
        raw["source_sha256"] = sha(program.encode())
        (rawdir / f"{label}.json").write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
        report["batches"].append({"label": label, "path": f"raw/{label}.json", "case_count": len(cases),
                                  "compile_status": batch.compile.status if batch.compile else None})
        report["execution_duration_ms_sum"] += sum(r.duration_ms for r in batch.results) + (batch.compile.duration_ms if batch.compile else 0)
        if len(batch.results) != len(cases) or [r.test_case_id for r in batch.results] != [c.id for c in cases]:
            raise RuntimeError("Sandbox returned missing/reordered case evidence")
        return batch.results

    oracles = {}
    try:
        # Validate the correct reference on all frozen/evaluation cases before any defect scoring.
        for name, cases in suites.items():
            oracle = execute(f"{name}-cobol", Language.cobol, source, cases)
            actual = execute(f"{name}-reference", Language.python, reference, cases)
            comparisons = [{"test_id": c.id, **compare_case(a, b, c.output_files)} for c, a, b in zip(cases, oracle, actual)]
            report["reference_validation"][name] = comparisons
            if any(c["outcome"] != "matched" or not c.get("exact_channels_equal") for c in comparisons):
                raise RuntimeError(f"Correct reference did not match exact COBOL channels: {name}")
            oracles[name] = oracle
            print(f"Reference validated: {name}, {len(cases)} cases", flush=True)
        for name in ("initial", "strengthened"):
            cases, defects = suites[name], {}
            for defect in catalog:
                filename = defect["file"]
                if Path(filename).name != filename:
                    raise ValueError("Defect path must be a filename")
                program = (ROOT / "evaluation/heldout_defects" / filename).read_text(encoding="utf-8-sig")
                actual = execute(f"{name}-{defect['defect_id']}", Language.python, program, cases)
                comparisons = [{"test_id": c.id, **compare_case(a, b, c.output_files)}
                               for c, a, b in zip(cases, oracles[name], actual)]
                witnesses = [c for c in comparisons if c["outcome"] == "mismatched"]
                errors = [c for c in comparisons if c["outcome"] == "execution_error"]
                broken = [c for c in comparisons if c["outcome"] == "infrastructure_error"]
                unknown = [c for c in comparisons if c["outcome"] == "unavailable_evidence"]
                status = ("infrastructure_error" if broken else "execution_error" if errors else "detected" if witnesses
                          else "unavailable_evidence" if unknown else "undetected")
                defects[defect["defect_id"]] = {"file": filename, "status": status, "witnesses": witnesses,
                    "execution_errors": errors, "infrastructure_errors": broken, "unavailable_evidence": unknown, "comparisons": comparisons,
                    "exact_channel_mismatches": sum(not c.get("exact_channels_equal", False) for c in comparisons)}
                print(f"{name} {defect['defect_id']}: {status} ({len(witnesses)} witnesses, {len(errors)} errors)", flush=True)
            counts = {key: sum(d["status"] == key for d in defects.values()) for key in
                      ("detected", "undetected", "execution_error", "infrastructure_error", "unavailable_evidence")}
            report["suites"][name] = {"case_count": len(cases), "suite_sha256": canonical([c.model_dump(mode="json") for c in cases]),
                "defects": defects, **counts, "denominator": 6, "detection_rate_percent": round(100 * counts["detected"] / 6, 4)}
        report["improvement_percentage_points"] = improvement_points(report["suites"]["initial"]["detected"], report["suites"]["strengthened"]["detected"])
        incomplete = any(s["execution_error"] or s["infrastructure_error"] or s["unavailable_evidence"]
                         for s in report["suites"].values())
        report["status"] = "completed_with_execution_errors" if incomplete else "completed"
    except Exception as error:
        report["status"] = "failed"
        report["error"] = f"{type(error).__name__}: {error}"
    finally:
        report["duration_seconds"] = round(time.monotonic() - started, 3)
        report["assets_unchanged"] = asset_check(manifest) == before_hashes
        after = inventory()
        report["cleanup"] = {"before": before, "after": after,
            "new_container_ids": sorted(set(after["container_ids"]) - set(before["container_ids"])),
            "new_sandbox_temp_directories": sorted(set(after["sandbox_temp_directories"]) - set(before["sandbox_temp_directories"]))}
        if not report["assets_unchanged"] or report["cleanup"]["new_container_ids"] or report["cleanup"]["new_sandbox_temp_directories"]:
            report["status"] = "failed"
            report["integrity_error"] = "Asset or cleanup integrity check failed"
        report["harness_sha256"] = sha(Path(__file__).read_bytes())
        (output / "results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation/final")
    args = parser.parse_args()
    report = run(args.output.resolve())
    print(json.dumps({k: report.get(k) for k in ("status", "duration_seconds", "case_executions_attempted", "improvement_percentage_points", "error")}, indent=2))
    return 0 if report["status"] == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
