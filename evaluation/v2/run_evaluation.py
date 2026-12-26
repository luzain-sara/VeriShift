"""v2 held-out evaluation. See README.md in this folder.

    python evaluation/v2/run_evaluation.py                    # real run: Docker required
    python evaluation/v2/run_evaluation.py --suite daily_accrual=export.json --model <gemini model>
    python evaluation/v2/run_evaluation.py --consistency      # host Python only; NOT an evaluation
    python evaluation/v2/run_evaluation.py --dataset DIR      # someone else's dataset: EXTERNAL_DATASETS.md

In a real run the original COBOL executed in the sandbox is the oracle. COBOL and the defects run
only there. Nothing is scored for a program whose reference or expected lines disagree with it.
The results file is rewritten after every program, so an interrupted run keeps what it measured."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(HERE)]
from app.config import settings  # noqa: E402
from app.evaluation_evidence import compare_outputs  # noqa: E402
from app.executor import sandbox  # noqa: E402
from app.pipeline.review import test_suite_sha256  # noqa: E402
from app.projects.dependencies import resolve_module  # noqa: E402
from app.schemas import Language, TestCase  # noqa: E402
import external_dataset  # noqa: E402

PROGRAMS = ("tiered_late_fee", "daily_accrual", "settlement")
CASE_TIMEOUT, COMPILE_TIMEOUT = 10, 60
DATASET = "verishift-v2-heldout-1"
RESULT_SCHEMA = "2"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def _json(path: Path):
    return json.loads(_text(path))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen_files() -> dict[str, str]:
    """Path -> SHA-256 of the LF-normalized content of every file that defines the dataset. The
    runner is not part of the data; each results file records its hash separately."""
    paths = sorted(p for p in (HERE / "programs").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    return {p.relative_to(HERE).as_posix(): _sha(_text(p)) for p in paths}


def check_manifest() -> str:
    recorded = _json(HERE / "manifest.json")["files"]
    if recorded != frozen_files():
        changed = sorted(set(recorded.items()) ^ set(frozen_files().items()))
        raise SystemExit("dataset differs from manifest.json: " + ", ".join(sorted({c[0] for c in changed})))
    return _sha(json.dumps(recorded, sort_keys=True))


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
    done = subprocess.run([sys.executable, "-I", "-c", source], input=stdin.encode("utf-8"), capture_output=True,
                          timeout=CASE_TIMEOUT)
    # surrogateescape keeps every byte: invalid output can never compare equal to an expected line
    out, err = (b.decode("utf-8", "surrogateescape").replace("\r\n", "\n") for b in (done.stdout, done.stderr))
    return out if done.returncode == 0 else f"exit {done.returncode}: {err[-500:]}"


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


def _verdict(left, right, declared=()) -> str:
    """'same', 'different' or 'unavailable'."""
    return compare_outputs(left, right, declared, normalize=lambda text: text.replace("\r\n", "\n"))


def _failure(result) -> dict:
    return {"status": "truncated" if result.truncated else result.status.value, "exit_code": result.exit_code,
            "stderr": result.stderr[:500]}


def _against(oracle: dict, results: dict, keys: list, declared: dict | None = None) -> dict:
    """One Python program against the COBOL outputs of one suite."""
    verdicts = {k: _verdict(oracle[k], results[k], (declared or {}).get(k, ()))
                for k in keys if _usable(results[k])}
    witnesses = [k[1] for k, v in verdicts.items() if v == "different"]
    unavailable = [k[1] for k, v in verdicts.items() if v == "unavailable"]
    errors = {k[1]: _failure(results[k]) for k in keys if not _usable(results[k])}
    if any(e["status"] == "infra_error" for e in errors.values()):
        status = "infrastructure_error"
    elif errors:
        status = "execution_error"
    else:
        status = "detected" if witnesses else "unavailable_evidence" if unavailable else "undetected"
    return {"status": status, "witnesses": witnesses, "errors": errors, "unavailable": unavailable}


def independent_defects(name: str) -> list[dict]:
    """Defects written by someone else, in independent/<program>/. Same format as defects.json plus
    `author`. Reported separately from the frozen set."""
    folder = HERE / "independent" / name
    if not (folder / "defects.json").is_file():
        return []
    taken = {d["id"] for d in load(name)["defects"]}
    defects = []
    for row in _json(folder / "defects.json"):
        missing = [k for k in ("id", "file", "category", "description", "author") if not row.get(k)]
        source = (folder / str(row.get("file"))).resolve()
        if missing or row["id"] in taken or folder.resolve() not in source.parents or not source.is_file():
            raise ValueError(f"independent/{name}: defect {row.get('id')!r} is incomplete (missing {missing}), "
                             "has a duplicate id, or names a file outside its folder")
        taken.add(row["id"])
        defects.append(row | {"source": _text(source)})
    return defects


def submitted_suite(name: str, path: str, program: dict) -> dict:
    """A suite given with --suite: a list of test cases, or a run or its export."""
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    export = raw if isinstance(raw, dict) else {}
    run = export.get("run") or export
    rows = raw if isinstance(raw, list) else run["test_cases"]
    cases = [TestCase.model_validate(row) for row in rows]
    heldout = {c.stdin for c in program["suites"]["heldout"]}
    record = {"file": Path(path).name, "cases": cases,  # held-out inputs in a suite mean it was not blind
              "heldout_inputs_present": sorted(c.id for c in cases if c.stdin in heldout)}
    if not run.get("cobol_source"):
        return record | {"run": None}
    reports = run.get("evidence") or {}
    mutation = reports.get("mutation") or run.get("mutation")
    provenance = export.get("provenance") or {}
    record["run"] = {
        "id": run.get("id"), "status": run.get("status"),
        "execution_mode": reports.get("execution_mode"),
        "candidate_sha256": _sha(run["python_source"]) if run.get("python_source") else None,
        "cobol_matches_dataset": run["cobol_source"].replace("\r\n", "\n").rstrip() == program["cobol"].rstrip(),
        "suite_sha256": test_suite_sha256(cases),
        "mutation": None if not mutation or "mutants" not in mutation else
        {k: mutation.get(k) for k in ("execution_mode", "candidate_sha256", "total", "killed", "survived",
                                      "timeout", "invalid", "suspected_equivalent", "score")}
        | {"outcomes": [{k: m.get(k) for k in ("id", "operator", "status", "killed_by")}
                        for m in mutation["mutants"]]},
        "unsupported_constructs": run.get("unsupported_constructs") or [],
        "limitations": reports.get("limitations") or [],
        "repair_models": (provenance.get("gemini") or {}).get("repair_models") or [],
        "latest_human_decision": export.get("latest_human_decision")}
    record["candidate_source"] = run.get("python_source")
    return record


def evaluate(name: str, submitted: list[dict]) -> dict:
    program = load(name)
    own = program["suites"]
    suites = own | {f"submitted:{n}.{s['file']}": s["cases"] for n, s in enumerate(submitted)}
    cases = {(kind, c.id): c for kind, suite in suites.items() for c in suite}
    ordered = [c.model_copy(update={"id": f"case{n}"}) for n, c in enumerate(cases.values())]
    declared = {key: case.output_files for key, case in cases.items()}
    started = time.monotonic()
    executed_ms = 0

    def run(language, source):
        nonlocal executed_ms
        batch = _run(language, source, ordered)
        executed_ms += sum(r.duration_ms for r in batch.results) + (batch.compile.duration_ms if batch.compile else 0)
        return batch, dict(zip(cases, batch.results))

    oracle_batch, oracle = run(Language.cobol, program["cobol"])
    reference = run(Language.python, program["reference"])[1]
    problems = []
    for key in cases:
        kind, identifier = key
        if not _usable(oracle[key]):
            problems.append(f"{kind}/{identifier}: COBOL {oracle[key].status.value}: {oracle[key].stderr[:300]}")
        elif kind in own and observed(oracle[key].stdout) != program["expected"][identifier]:
            problems.append(f"{kind}/{identifier}: COBOL gives {observed(oracle[key].stdout)}")
        elif not _usable(reference[key]):
            problems.append(f"{kind}/{identifier}: reference.py differs from COBOL")
        elif (verdict := _verdict(oracle[key], reference[key], declared[key])) != "same":
            problems.append(f"{kind}/{identifier}: " + ("reference.py differs from COBOL" if verdict == "different"
                                                        else "evidence unavailable to compare reference.py"))
    compiled = oracle_batch.compile
    report = {
        "status": "not_scored" if problems else "scored", "execution_mode": oracle_batch.execution_mode,
        "cobol_sha256": _sha(program["cobol"]), "reference_sha256": _sha(program["reference"]),
        "compile": None if compiled is None else {
            "status": compiled.status, "stderr": compiled.stderr[:2000], "duration_ms": compiled.duration_ms},
        "suites_info": {kind: {"cases": len(suite), "suite_sha256": test_suite_sha256(suite)}
                        for kind, suite in suites.items()},
        "dataset_problems": problems, "suites": None, "independent": None,
        "submitted": [{k: v for k, v in s.items() if k not in ("cases", "candidate_source")} for s in submitted]}

    if not problems:  # an invalid oracle or reference makes detection counts meaningless
        def score(defects: list[dict]) -> dict:
            table = {kind: {} for kind in suites}
            for defect in defects:
                results = run(Language.python, defect["source"])[1]
                for kind, suite in suites.items():
                    table[kind][defect["id"]] = {
                        "category": defect["category"], "defect_sha256": _sha(defect["source"]),
                        **({"author": defect["author"]} if "author" in defect else {}),
                        **_against(oracle, results, [(kind, c.id) for c in suite], declared)}
            return table

        report["suites"] = score(program["defects"])
        extra = independent_defects(name)
        report["independent"] = score(extra) if extra else None
        for entry, given in zip(report["submitted"], submitted):
            candidate = given.get("candidate_source")
            if candidate and entry["run"]["cobol_matches_dataset"]:  # does the translation hold up?
                results = run(Language.python, candidate)[1]
                entry["candidate_against_cobol"] = {}
                for kind, suite in own.items():
                    outcome = _against(oracle, results, [(kind, c.id) for c in suite], declared)
                    entry["candidate_against_cobol"][kind] = {
                        "cases": len(suite), "mismatched": outcome["witnesses"], "errors": outcome["errors"],
                        "unavailable": outcome["unavailable"]}
    report["execution_ms"] = executed_ms
    report["wall_seconds"] = round(time.monotonic() - started, 1)
    return report


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def image_id(image: str) -> str | None:
    """The exact image that ran, so a rebuilt tag does not look like the same environment."""
    try:
        done = subprocess.run([settings.docker_bin, "image", "inspect", "--format", "{{.Id}}", image],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--consistency", action="store_true")
    parser.add_argument("--suite", action="append", default=[], metavar="PROGRAM=FILE")
    parser.add_argument("--model", help="Gemini model the backend used for the submitted runs; runs do not record it")
    parser.add_argument("--output", type=Path, default=HERE / "results")
    parser.add_argument("--dataset", type=Path, help="evaluate an external dataset folder instead of the frozen set")
    parser.add_argument("--validate", action="store_true", help="with --dataset: check its structure, run nothing")
    args = parser.parse_args()
    if args.dataset:
        if args.consistency:
            raise SystemExit("--consistency runs programs on the host; it is not available for external datasets")
        return external_dataset.main(args, submitted_suite=submitted_suite, git=_git, image_id=image_id)
    if args.validate:
        raise SystemExit("--validate needs --dataset")
    digest = check_manifest()

    if args.consistency:
        print("CONSISTENCY CHECK ONLY: host Python, no COBOL. These are not evaluation results.")
        outcome = {name: consistency(name) for name in PROGRAMS}
        print(json.dumps(outcome, indent=2))
        return 1 if any(o["reference_differs_from_expected"] for o in outcome.values()) else 0

    submitted: dict[str, list] = {name: [] for name in PROGRAMS}
    for value in args.suite:
        name, _, path = value.partition("=")
        if name not in PROGRAMS or not path:
            raise SystemExit("--suite expects <program>=<file.json>; programs: " + ", ".join(PROGRAMS))
        submitted[name].append(submitted_suite(name, path, load(name)))
    for name in PROGRAMS:
        independent_defects(name)  # a malformed file stops the run before anything executes

    available, why = sandbox.docker_available()
    if not available:
        print(f"NOT RUN: real Docker is required ({why}). No results were written.")
        return 2
    started = datetime.now(timezone.utc)
    report = {
        "result_schema": RESULT_SCHEMA, "complete": False, "started_utc": started.isoformat(),
        "finished_utc": None, "dataset": DATASET, "dataset_sha256": digest,
        "harness_sha256": _sha(_text(Path(__file__))), "commit": _git("rev-parse", "HEAD"),
        "worktree_modified": bool(_git("status", "--porcelain", "--untracked-files=no")),
        "platform": platform.platform(), "python": platform.python_version(), "execution_mode": "docker",
        "docker": why, "images": {"cobol": image_id(settings.cobol_image), "python": image_id(settings.python_image)},
        "model": {"translation_model": args.model,
                  "source": "declared on the command line" if args.model else "not declared; runs do not record it",
                  "token_usage": None, "note": "Token usage and cost are not recorded by the backend."},
        "programs": {}}
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output / f"{started:%Y%m%dT%H%M%S%fZ}.json"

    def save():
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for name in PROGRAMS:
        try:
            entry = evaluate(name, submitted[name])
        except Exception as error:  # noqa: BLE001 - recorded; the other programs are still measured
            entry = {"status": "failed", "error": f"{type(error).__name__}: {error}"[:2000]}
        report["programs"][name] = entry
        save()
        if entry["status"] == "failed":
            print(f"{name}: FAILED: {entry['error']}")
        elif entry["status"] == "not_scored":
            print(f"{name}: NOT SCORED", *entry["dataset_problems"][:10], sep="\n  ")
        else:
            for label, table in (("", entry["suites"]), (" independent", entry["independent"] or {})):
                for kind, defects in table.items():
                    detected = sum(d["status"] == "detected" for d in defects.values())
                    errors = sum(d["status"] in ("execution_error", "infrastructure_error") for d in defects.values())
                    unknown = sum(d["status"] == "unavailable_evidence" for d in defects.values())
                    print(f"{name}{label} [{kind}]: {detected}/{len(defects)} detected, {errors} execution errors, "
                          f"{unknown} without evidence")
    report["complete"], report["finished_utc"] = True, datetime.now(timezone.utc).isoformat()
    save()
    print("results:", target)
    return 0 if all(p["status"] == "scored" for p in report["programs"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
