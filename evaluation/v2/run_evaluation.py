"""v2 held-out evaluation. See README.md in this folder.

    python evaluation/v2/run_evaluation.py                    # real run: Docker required
    python evaluation/v2/run_evaluation.py --suite daily_accrual=export.json
    python evaluation/v2/run_evaluation.py --consistency      # host Python only; NOT an evaluation

In a real run the original COBOL executed in the sandbox is the oracle. COBOL and the defects run
only there. Nothing is scored for a program whose reference or expected lines disagree with it."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.executor import sandbox  # noqa: E402
from app.projects.dependencies import resolve_module  # noqa: E402
from app.schemas import Language, TestCase  # noqa: E402

PROGRAMS = ("tiered_late_fee", "daily_accrual", "settlement")
CASE_TIMEOUT, COMPILE_TIMEOUT = 10, 60


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def _json(path: Path):
    return json.loads(_text(path))


def frozen_files() -> dict[str, str]:
    """Path -> SHA-256 of the LF-normalized content of every file that defines the dataset."""
    paths = sorted(p for p in (HERE / "programs").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    return {p.relative_to(HERE).as_posix(): hashlib.sha256(_text(p).encode("utf-8")).hexdigest()
            for p in [*paths, HERE / "run_evaluation.py"]}


def check_manifest() -> str:
    recorded = _json(HERE / "manifest.json")["files"]
    if recorded != frozen_files():
        changed = sorted(set(recorded.items()) ^ set(frozen_files().items()))
        raise SystemExit("dataset differs from manifest.json: " + ", ".join(sorted({c[0] for c in changed})))
    return hashlib.sha256(json.dumps(recorded, sort_keys=True).encode("utf-8")).hexdigest()


def load(name: str) -> dict:
    folder = HERE / "programs" / name
    files = {p.relative_to(folder).as_posix(): _text(p)
             for p in folder.rglob("*") if p.suffix in (".cbl", ".cpy")}
    resolved = resolve_module(files, "program.cbl")
    if not resolved["supported"]:
        raise SystemExit(f"{name}: copybooks did not resolve: {resolved['issues']}")
    return {"name": name, "cobol": resolved["source"], "reference": _text(folder / "reference.py"),
            "suites": {kind: [TestCase.model_validate(c) for c in _json(folder / f"{kind}_suite.json")]
                       for kind in ("initial", "heldout")},
            "expected": _json(folder / "expected.json"),
            "defects": [d | {"source": _text(folder / "defects" / d["file"])}
                        for d in _json(folder / "defects.json")]}


def observed(stdout: str) -> list[str]:
    return [line for line in stdout.splitlines() if line.startswith(("RESULT|", "RECORDS_PROCESSED|"))]


# ---------- offline consistency (host Python; no COBOL) ----------

def _host(source: str, stdin: str) -> str:
    done = subprocess.run([sys.executable, "-I", "-c", source], input=stdin, capture_output=True, text=True,
                          timeout=CASE_TIMEOUT)
    return done.stdout if done.returncode == 0 else f"exit {done.returncode}: {done.stderr[-500:]}"


def consistency(name: str) -> dict:
    """Do the hand-derived lines, the reference and the defects agree with each other?"""
    program = load(name)
    cases = [c for suite in program["suites"].values() for c in suite]
    wrong = {c.id: got for c in cases
             if (got := observed(_host(program["reference"], c.stdin))) != program["expected"][c.id]}
    detected = {kind: [d["id"] for d in program["defects"]
                       if any(observed(_host(d["source"], c.stdin)) != program["expected"][c.id] for c in suite)]
                for kind, suite in program["suites"].items()}
    return {"cases": len(cases), "reference_differs_from_expected": wrong,
            "defects": len(program["defects"]), "defects_differing_from_expected": detected}


# ---------- real evaluation ----------

def _run(language: Language, source: str, cases: list[TestCase]):
    batch = sandbox.run_batch(language, source, cases, case_timeout=CASE_TIMEOUT, compile_timeout=COMPILE_TIMEOUT)
    if [r.test_case_id for r in batch.results] != [c.id for c in cases]:
        raise RuntimeError("sandbox returned missing or reordered results")
    if any(r.execution_mode != "docker" for r in batch.results):
        raise RuntimeError("a result did not come from Docker; nothing may be reported")
    return batch


def _usable(result) -> bool:
    return result.status == "ok" and result.exit_code == 0 and not result.truncated


def _same(left, right) -> bool:
    return (left.stdout.replace("\r\n", "\n") == right.stdout.replace("\r\n", "\n")
            and left.stderr == right.stderr)


def evaluate(name: str, extra: dict[str, list[TestCase]]) -> dict:
    program = load(name)
    suites = program["suites"] | extra
    cases = {(kind, c.id): c for kind, suite in suites.items() for c in suite}
    ordered = [c.model_copy(update={"id": f"{kind}.{i}"}) for (kind, i), c in cases.items()]
    oracle_batch = _run(Language.cobol, program["cobol"], ordered)
    oracle = dict(zip(cases, oracle_batch.results))
    reference = dict(zip(cases, _run(Language.python, program["reference"], ordered).results))
    problems = []
    for key, case in cases.items():
        kind, identifier = key
        if not _usable(oracle[key]):
            problems.append(f"{kind}/{identifier}: COBOL {oracle[key].status}: {oracle[key].stderr[:300]}")
        elif kind in program["suites"] and observed(oracle[key].stdout) != program["expected"][identifier]:
            problems.append(f"{kind}/{identifier}: COBOL gives {observed(oracle[key].stdout)}")
        elif not (_usable(reference[key]) and _same(oracle[key], reference[key])):
            problems.append(f"{kind}/{identifier}: reference.py differs from COBOL")
    report = {"cases": {kind: len(suite) for kind, suite in suites.items()},
              "compile": oracle_batch.compile.status if oracle_batch.compile else None,
              "dataset_problems": problems, "suites": None}
    if problems:
        return report  # an invalid oracle or reference makes detection counts meaningless

    report["suites"] = {kind: {} for kind in suites}
    for defect in program["defects"]:
        results = dict(zip(cases, _run(Language.python, defect["source"], ordered).results))
        for kind, suite in suites.items():
            keys = [(kind, c.id) for c in suite]
            witnesses = [k[1] for k in keys if _usable(results[k]) and not _same(oracle[k], results[k])]
            errors = [k[1] for k in keys if not _usable(results[k])]
            status = "execution_error" if errors else "detected" if witnesses else "undetected"
            report["suites"][kind][defect["id"]] = {"category": defect["category"], "status": status,
                                                    "witnesses": witnesses, "errors": errors}
    return report


def _extra_suites(values: list[str]) -> dict[str, dict[str, list[TestCase]]]:
    """--suite program=file.json: a list of test cases, or an object with `test_cases` (a run)."""
    extra: dict[str, dict] = {}
    for value in values:
        name, _, path = value.partition("=")
        if name not in PROGRAMS or not path:
            raise SystemExit("--suite expects <program>=<file.json>; programs: " + ", ".join(PROGRAMS))
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        rows = raw if isinstance(raw, list) else raw.get("test_cases") or raw["run"]["test_cases"]
        extra.setdefault(name, {})[Path(path).stem] = [TestCase.model_validate(row) for row in rows]
    return extra


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--consistency", action="store_true")
    parser.add_argument("--suite", action="append", default=[], metavar="PROGRAM=FILE")
    parser.add_argument("--output", type=Path, default=HERE / "results")
    args = parser.parse_args()
    digest = check_manifest()

    if args.consistency:
        print("CONSISTENCY CHECK ONLY: host Python, no COBOL. These are not evaluation results.")
        outcome = {name: consistency(name) for name in PROGRAMS}
        print(json.dumps(outcome, indent=2))
        return 1 if any(o["reference_differs_from_expected"] for o in outcome.values()) else 0

    extra = _extra_suites(args.suite)
    available, why = sandbox.docker_available()
    if not available:
        print(f"NOT RUN: real Docker is required ({why}). No results were written.")
        return 2
    report = {"started_utc": datetime.now(timezone.utc).isoformat(), "dataset_sha256": digest,
              "commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                                       text=True).stdout.strip(),
              "platform": platform.platform(), "docker": why, "programs": {}}
    for name in PROGRAMS:
        report["programs"][name] = evaluate(name, extra.get(name, {}))
        entry = report["programs"][name]
        if entry["dataset_problems"]:
            print(f"{name}: NOT SCORED", *entry["dataset_problems"][:10], sep="\n  ")
            continue
        for kind, defects in entry["suites"].items():
            detected = sum(d["status"] == "detected" for d in defects.values())
            errors = sum(d["status"] == "execution_error" for d in defects.values())
            print(f"{name} [{kind}]: {detected}/{len(defects)} defects detected, {errors} execution errors")
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("results:", target)
    return 1 if any(p["dataset_problems"] for p in report["programs"].values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
