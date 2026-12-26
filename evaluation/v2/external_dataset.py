"""Evaluation of a dataset supplied from outside this repository's frozen sets.

    python evaluation/v2/run_evaluation.py --dataset DIR --validate   # structure only, nothing runs
    python evaluation/v2/run_evaluation.py --dataset DIR              # real run: Docker required

See EXTERNAL_DATASETS.md for the format. Nothing from a dataset ever runs on the host: COBOL and
Python run only in the sandbox, and the COBOL's real output is the oracle. Expected outputs check
the oracle and the reference; a disagreement means nothing is scored for that program."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import time
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from typing_extensions import Annotated

from app.config import settings
from app.evaluation_evidence import compare_channel, compare_outputs
from app.executor import sandbox
from app.pipeline.review import test_suite_sha256
from app.projects.dependencies import resolve_module
from app.projects.ingest import COPYBOOK_SUFFIXES, PROGRAM_SUFFIXES
from app.schemas import Language, TestCase

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESULT_SCHEMA = "external-1"
CASE_TIMEOUT, COMPILE_TIMEOUT = 10, 60
MAX_FILE_BYTES, MAX_CASES = 500_000, 500  # the limits of a run
RAN = ("ok", "runtime_error", "timeout")

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")]
Words = Annotated[str, Field(min_length=1, max_length=2000)]


class DatasetError(Exception):
    """The dataset cannot be read as described. Nothing has been executed."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)  # a misspelt key is an error, not ignored


class CandidateEntry(_Strict):
    id: Name
    file: str
    kind: Literal["reference", "defect", "candidate"]
    category: Optional[Words] = None
    description: Optional[Words] = None
    author: Optional[Words] = None


class ProgramEntry(_Strict):
    name: Name
    source: str
    copybooks: list[str] = []
    cases: str
    candidates: list[CandidateEntry] = []


class Manifest(_Strict):
    schema_version: Literal["1"]
    dataset: Name
    author: Words
    description: str = ""
    synthetic: bool = False
    programs: list[ProgramEntry] = Field(min_length=1, max_length=100)


class Case(_Strict):
    id: Name
    stdin: str = ""
    expected_stdout: Optional[str] = None
    files: dict[str, str] = {}
    expected_files: dict[str, str] = {}
    output_files: list[str] = []
    description: Optional[str] = None

    def test_case(self) -> TestCase:
        outputs = sorted(set(self.output_files) | set(self.expected_files))
        return TestCase(id=self.id, stdin=self.stdin, files=self.files, output_files=outputs,
                        description=self.description)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n")


# ---------- loading and validation ----------

class _Reader:
    """Reads files that the manifest names, only from inside the dataset folder."""

    def __init__(self, root: Path):
        self.root, self.hashes = root.resolve(), {}

    def text(self, relative: str, suffixes: tuple[str, ...]) -> str:
        path = Path(relative)
        target = (self.root / path).resolve()
        if path.is_absolute() or not target.is_relative_to(self.root):
            raise DatasetError(f"{relative!r} is outside the dataset folder")
        if not relative.casefold().endswith(suffixes):
            raise DatasetError(f"{relative!r}: expected a file ending in {' or '.join(suffixes)}")
        if not target.is_file():
            raise DatasetError(f"{relative!r} does not exist")
        if target.stat().st_size > MAX_FILE_BYTES:
            raise DatasetError(f"{relative!r} is larger than {MAX_FILE_BYTES} bytes")
        try:
            text = _lf(target.read_text(encoding="utf-8-sig"))
        except UnicodeDecodeError as error:
            raise DatasetError(f"{relative!r} is not UTF-8 text") from error
        if "\x00" in text:
            raise DatasetError(f"{relative!r} is not a text file")
        self.hashes[path.as_posix()] = _sha(text)
        return text


def _parse(model, raw, where: str):
    try:
        return model.model_validate(raw)
    except ValidationError as error:
        problems = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or '(top)'}: {e['msg']}" for e in error.errors()[:8])
        raise DatasetError(f"{where}: {problems}") from error


def _json(text: str, where: str):
    try:
        return json.loads(text)
    except ValueError as error:
        raise DatasetError(f"{where} is not valid JSON: {error}") from error


def _unique(values: list[str], what: str) -> None:
    repeated = sorted(v for v, n in Counter(v.casefold() for v in values).items() if n > 1)
    if repeated:
        raise DatasetError(f"duplicate {what}: {', '.join(repeated)}")


def _unsupported_case(case: TestCase) -> str | None:
    """Why the sandbox cannot run this case, by the sandbox's own rules."""
    try:
        sandbox._check_case_limits(case)
        for name in [*case.files, *case.output_files]:
            sandbox._safe_name(name)
    except ValueError as error:
        return str(error)
    return None


def load(path: Path) -> dict:
    """The whole dataset, validated, before anything runs."""
    manifest_path = path / "dataset.json" if path.is_dir() else path
    if not manifest_path.is_file():
        raise DatasetError(f"no dataset.json at {path.name!r}")
    reader = _Reader(manifest_path.parent)
    manifest = _parse(Manifest, _json(reader.text(manifest_path.name, (".json",)), "dataset.json"), "dataset.json")
    _unique([p.name for p in manifest.programs], "program name")
    programs = []
    for entry in manifest.programs:
        where = f"program {entry.name!r}"
        _unique([c.id for c in entry.candidates], f"candidate id in {where}")
        kinds = Counter(c.kind for c in entry.candidates)
        if kinds["reference"] > 1:
            raise DatasetError(f"{where}: more than one reference")
        if kinds["defect"] and not kinds["reference"]:
            raise DatasetError(f"{where}: defects need a reference, to show the COBOL agrees without them")
        for c in entry.candidates:
            if c.kind == "defect" and not (c.category and c.description):
                raise DatasetError(f"{where}: defect {c.id!r} needs a category and a description")
        files = {Path(entry.source).as_posix(): reader.text(entry.source, PROGRAM_SUFFIXES)}
        for copybook in entry.copybooks:
            files[Path(copybook).as_posix()] = reader.text(copybook, COPYBOOK_SUFFIXES)
        rows = _json(reader.text(entry.cases, (".json",)), entry.cases)
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CASES:
            raise DatasetError(f"{where}: {entry.cases} must be a list of 1 to {MAX_CASES} cases")
        cases = [_parse(Case, row, f"{where} case {n}") for n, row in enumerate(rows, 1)]
        _unique([c.id for c in cases], f"case id in {where}")
        candidates = [c.model_dump(exclude_none=True) | {"source": reader.text(c.file, (".py",))}
                      for c in entry.candidates]
        resolved = resolve_module(files, Path(entry.source).as_posix())
        tests = [c.test_case() for c in cases]
        skipped = {t.id: why for t in tests if (why := _unsupported_case(t))}
        programs.append({"name": entry.name, "resolved": resolved, "candidates": candidates,
                         "cases": {c.id: c for c in cases}, "tests": tests, "skipped": skipped})
    return {"manifest": manifest, "programs": programs, "files": dict(sorted(reader.hashes.items())),
            "root": reader.root}


def describe(dataset: dict) -> dict:
    """What would run, without running it."""
    return {program["name"]: {
        "supported": program["resolved"]["supported"],
        "issues": program["resolved"]["issues"],
        "cases": len(program["tests"]), "unsupported_cases": program["skipped"],
        "candidates": {c["id"]: c["kind"] for c in program["candidates"]}}
        for program in dataset["programs"]}


# ---------- execution ----------

class _Executions:
    """Runs batches in the sandbox and counts what really ran."""

    def __init__(self):
        self.attempted = self.ran = 0

    def __call__(self, language: Language, source: str, tests: list[TestCase]):
        batch = sandbox.run_batch(language, source, tests, case_timeout=CASE_TIMEOUT,
                                  compile_timeout=COMPILE_TIMEOUT)
        if [r.test_case_id for r in batch.results] != [t.id for t in tests]:
            raise RuntimeError("sandbox returned missing or reordered results")
        if any(r.execution_mode != "docker" for r in batch.results):
            raise RuntimeError("a result did not come from Docker; nothing may be reported")
        self.attempted += len(tests)
        # A compile that failed or timed out stamps every case, although no program ran. Python is
        # parsed only once launched: a file that does not parse ran none of its code.
        if batch.compile is None or batch.compile.status in ("ok", "not_applicable"):
            self.ran += sum(r.status in RAN and (_failure(r) or {}).get("status") != "compile_error"
                            for r in batch.results)
        return batch

    def summary(self) -> dict:
        return {"status": "real_sandbox" if self.ran else "not_run", "configured_mode": "docker",
                "case_executions_attempted": self.attempted, "case_executions_ran": self.ran}


FAILED = ("compile_error", "execution_error", "infrastructure_error", "unavailable_evidence")


def _failure(result) -> dict | None:
    """None when the output can be compared; otherwise what went wrong."""
    if result.status == "ok" and result.exit_code == 0 and not result.truncated:
        return None
    status = "truncated" if result.truncated else result.status.value
    # A file the interpreter rejects has no "Traceback" header; a SyntaxError raised while running does.
    text = result.stderr.lstrip()
    if (status == "runtime_error" and not result.stdout and text.startswith('File "/src/program.py"')
            and any(line.startswith(("SyntaxError:", "IndentationError:", "TabError:")) for line in text.splitlines())):
        status = "compile_error"
    return {"status": status, "exit_code": result.exit_code, "stderr": result.stderr[-500:]}


def _kind(errors: dict, otherwise: str = "execution_error") -> str:
    """One status for several failed cases. Any infrastructure failure means nothing can be concluded."""
    found = {e["status"] for e in errors.values()}
    if "infra_error" in found:
        return "infrastructure_error"
    return "compile_error" if found == {"compile_error"} else otherwise


def _outputs(result) -> tuple:
    return _lf(result.stdout), result.stderr, {name: _lf(text) for name, text in result.output_files.items()}


def _compare(run: _Executions, oracle: dict, candidate: dict, tests: list[TestCase]) -> dict:
    """One Python program against the COBOL outputs."""
    results = run(Language.python, candidate["source"], tests).results
    errors = {r.test_case_id: failed for r in results if (failed := _failure(r))}
    declared = {t.id: t.output_files for t in tests}
    verdicts = {r.test_case_id: compare_outputs(oracle[r.test_case_id], r, declared[r.test_case_id], normalize=_lf)
                for r in results if r.test_case_id not in errors}
    witnesses = [k for k, v in verdicts.items() if v == "different"]
    unavailable = [k for k, v in verdicts.items() if v == "unavailable"]
    if errors:
        status = _kind(errors)
    elif unavailable and not (witnesses and candidate["kind"] != "reference"):
        status = "unavailable_evidence"
    elif candidate["kind"] == "defect":
        status = "detected" if witnesses else "undetected"
    else:
        status = "differs" if witnesses else "matches"
    record = {k: candidate[k] for k in ("kind", "category", "description", "author") if k in candidate}
    return record | {"sha256": _sha(candidate["source"]), "status": status, "witnesses": witnesses,
                     "errors": errors, "unavailable": unavailable, "cases_run": len(tests) - len(errors)}


def _oracle(run: _Executions, cobol: str, tests: list[TestCase]) -> tuple[str, dict, dict, dict]:
    """(status, compile record, results by case, failures). Status is 'ok' only when every case ran."""
    batch = run(Language.cobol, cobol, tests)
    compiled = batch.compile
    record = None if compiled is None else {"status": compiled.status, "stderr": compiled.stderr[:2000],
                                            "duration_ms": compiled.duration_ms}
    results = {r.test_case_id: r for r in batch.results}
    if compiled is not None and compiled.status == "compile_error":
        return "compile_error", record, results, {}
    errors = {key: failed for key, r in results.items() if (failed := _failure(r))}
    broken = errors or (compiled is not None and compiled.status != "ok")
    return _kind(errors) if broken else "ok", record, results, errors


def _against_expected(cases: dict, oracle: dict) -> list[dict]:
    found = []
    for identifier, result in oracle.items():
        case, produced = cases[identifier], _outputs(result)
        # An expectation is UTF-8 text: output that was not, or may have lost bytes, cannot meet it.
        lossy = {channel for channel, text in [("stdout", result.stdout)] +
                 [(f"file:{n}", t) for n, t in result.output_files.items()]
                 if compare_channel(result, result, channel, text, text) == "unavailable"
                 or channel in (getattr(result, "undecoded_sha256", None) or {})}
        if case.expected_stdout is not None and (
                "stdout" in lossy or produced[0].rstrip("\n") != _lf(case.expected_stdout).rstrip("\n")):
            found.append({"case": identifier, "what": "expected_stdout", "expected": case.expected_stdout[:2000],
                          "cobol": produced[0][:2000]})
        for name, text in case.expected_files.items():
            if (name not in produced[2] or f"file:{name}" in lossy
                    or produced[2][name].rstrip("\n") != _lf(text).rstrip("\n")):
                found.append({"case": identifier, "what": f"expected_files[{name}]", "expected": text[:2000],
                              "cobol": produced[2].get(name, "<no such file>")[:2000]})
    return found


def _submitted(run: _Executions, program: dict, given: dict) -> dict:
    """A suite VeriShift built (from a run export), measured against this program's defects."""
    tests = [t.model_copy(update={"id": f"case{n}"}) for n, t in enumerate(given["cases"])]
    entry = {k: v for k, v in given.items() if k not in ("cases", "candidate_source")}
    entry |= {"suite_sha256": test_suite_sha256(given["cases"]), "cases": len(tests), "status": "scored",
              "errors": {}, "defects": None}
    cobol = program["resolved"]["source"]
    status, _, oracle, errors = _oracle(run, cobol, tests)
    reference = next((c for c in program["candidates"] if c["kind"] == "reference"), None)
    if status != "ok":
        return entry | {"status": status, "errors": errors}
    if reference and (checked := _compare(run, oracle, reference, tests)["status"]) != "matches":
        why = ("evidence unavailable on this suite" if checked == "unavailable_evidence"
               else "differs from COBOL on this suite")
        return entry | {"status": "not_scored", "errors": {"reference": why}}
    entry["defects"] = {c["id"]: _compare(run, oracle, c, tests)
                        for c in program["candidates"] if c["kind"] == "defect"}
    return entry


def evaluate(program: dict, submitted: list[dict]) -> dict:
    run = _Executions()
    resolved, started = program["resolved"], time.monotonic()
    entry = {"status": "unsupported", "cobol_sha256": None, "used_files": resolved["used_files"],
             "dependency_notes": resolved["issues"], "compile": None,
             "cases": {"total": len(program["tests"]), "suite_sha256": test_suite_sha256(program["tests"]),
                       "with_expected": sum(c.expected_stdout is not None or bool(c.expected_files)
                                            for c in program["cases"].values())},
             "unsupported_cases": program["skipped"], "disagreements": [], "errors": [], "candidates": {},
             "submitted": []}
    tests = [t for t in program["tests"] if t.id not in program["skipped"]]
    if resolved["supported"] and tests:
        cobol = resolved["source"]
        entry["cobol_sha256"] = _sha(cobol)
        entry["cases"]["executed_suite_sha256"] = test_suite_sha256(tests)
        status, entry["compile"], oracle, errors = _oracle(run, cobol, tests)
        entry["errors"] = [{"program": "cobol", "case": k, **v} for k, v in errors.items()]
        if status == "ok":
            entry["disagreements"] = _against_expected(program["cases"], oracle)
            reference = next((c for c in program["candidates"] if c["kind"] == "reference"), None)
            status = "scored"
            if reference:
                checked = entry["candidates"][reference["id"]] = _compare(run, oracle, reference, tests)
                if checked["status"] in FAILED:
                    status = checked["status"]
                elif checked["status"] == "differs":
                    entry["disagreements"] += [{"case": k, "what": "reference"} for k in checked["witnesses"]]
            if status == "scored" and entry["disagreements"]:
                status = "not_scored"
            if status == "scored":
                for candidate in program["candidates"]:
                    if candidate is not reference:
                        entry["candidates"][candidate["id"]] = _compare(run, oracle, candidate, tests)
                for given in submitted:
                    record = _submitted(run, program, given)
                    candidate = given.get("candidate_source")
                    if candidate and record["run"]["cobol_matches_dataset"]:  # does the translation hold up?
                        record["candidate_against_cobol"] = _compare(
                            run, oracle, {"kind": "candidate", "source": candidate}, tests)
                    entry["submitted"].append(record)
        entry["status"] = status
    entry["execution"] = run.summary()
    entry["wall_seconds"] = round(time.monotonic() - started, 1)
    return entry


def summarize(programs: dict) -> dict:
    """Compilation errors, execution errors and unsupported work, each listed on its own."""
    lists = {"compile_errors": [], "execution_errors": [], "infrastructure_errors": [], "unsupported": [],
             "unavailable_evidence": [], "not_scored": [], "failed": []}
    by_status = {"compile_error": "compile_errors", "execution_error": "execution_errors",
                 "infrastructure_error": "infrastructure_errors", "unavailable_evidence": "unavailable_evidence",
                 "unsupported": "unsupported", "not_scored": "not_scored", "failed": "failed"}
    for name, entry in programs.items():
        if entry["status"] in by_status:
            lists[by_status[entry["status"]]].append(name)
        lists["unsupported"] += [f"{name}/case {k}" for k in entry.get("unsupported_cases", {})]
        for identifier, candidate in entry.get("candidates", {}).items():
            if candidate["status"] in FAILED:
                lists[by_status[candidate["status"]]].append(f"{name}/{identifier}")
    execution = [e["execution"] for e in programs.values() if "execution" in e]
    ran = sum(e["case_executions_ran"] for e in execution)
    return {"programs": dict(Counter(e["status"] for e in programs.values())), **lists,
            "execution": {"status": "real_sandbox" if ran else "not_run", "configured_mode": "docker",
                          "case_executions_attempted": sum(e["case_executions_attempted"] for e in execution),
                          "case_executions_ran": ran}}


# ---------- command line ----------

def _committed(folder: Path, git) -> bool | None:
    """Whether the dataset is committed here unchanged; None when it lives outside the repository."""
    if not folder.is_relative_to(ROOT):
        return None
    relative = folder.relative_to(ROOT).as_posix()
    return bool(git("ls-files", "--", relative)) and not git("status", "--porcelain", "--untracked-files=all",
                                                             "--", relative)


def main(args, *, submitted_suite, git, image_id) -> int:
    try:
        dataset = load(args.dataset)
    except DatasetError as error:
        raise SystemExit(f"invalid dataset: {error}")
    manifest = dataset["manifest"]
    names = [p["name"] for p in dataset["programs"]]
    if args.validate:
        print(json.dumps({"dataset": manifest.dataset, "nothing_was_executed": True,
                          "programs": describe(dataset)}, indent=2))
        return 0

    submitted: dict[str, list] = {name: [] for name in names}
    for value in args.suite:
        name, _, path = value.partition("=")
        if name not in submitted or not path:
            raise SystemExit("--suite expects <program>=<file.json>; programs: " + ", ".join(names))
        program = dataset["programs"][names.index(name)]
        if not program["resolved"]["supported"]:
            raise SystemExit(f"--suite: program {name!r} is unsupported, so no suite can be measured on it")
        submitted[name].append(submitted_suite(
            name, path, {"cobol": program["resolved"]["source"], "suites": {"heldout": program["tests"]}}))

    available, why = sandbox.docker_available()
    if not available:
        print(f"NOT RUN: real Docker is required ({why}). No results were written.")
        return 2
    started = datetime.now(timezone.utc)
    location = (dataset["root"].relative_to(ROOT).as_posix() if dataset["root"].is_relative_to(ROOT)
                else "outside the repository")  # never a local path in a results file
    report = {
        "result_schema": RESULT_SCHEMA, "complete": False, "started_utc": started.isoformat(), "finished_utc": None,
        "dataset": {"name": manifest.dataset, "author": manifest.author, "description": manifest.description,
                    "synthetic": manifest.synthetic, "location": location,
                    "committed": _committed(dataset["root"], git), "files": dataset["files"],
                    "sha256": _sha(json.dumps(dataset["files"], sort_keys=True))},
        "harness_sha256": {name: _sha(_lf((HERE / name).read_text(encoding="utf-8")))
                           for name in ("run_evaluation.py", "external_dataset.py")},
        "commit": git("rev-parse", "HEAD"),
        "worktree_modified": bool(git("status", "--porcelain", "--untracked-files=no")),
        "platform": platform.platform(), "python": platform.python_version(), "docker": why,
        "images": {"cobol": image_id(settings.cobol_image), "python": image_id(settings.python_image)},
        "model": {"translation_model": args.model,
                  "source": "declared on the command line" if args.model else "not declared; runs do not record it",
                  "token_usage": None},
        "programs": {}, "summary": None}
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output / f"external-{manifest.dataset}-{started:%Y%m%dT%H%M%S%fZ}.json"

    def save():
        report["summary"] = summarize(report["programs"])
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for program in dataset["programs"]:
        name = program["name"]
        try:
            entry = evaluate(program, submitted[name])
        except Exception as error:  # noqa: BLE001 - recorded; the other programs are still measured
            entry = {"status": "failed", "error": f"{type(error).__name__}: {error}"[:2000]}
        report["programs"][name] = entry
        save()
        counts = Counter(c["status"] for c in entry.get("candidates", {}).values())
        print(f"{name}: {entry['status']}", dict(counts) if counts else entry.get("error", ""))
    report["complete"], report["finished_utc"] = True, datetime.now(timezone.utc).isoformat()
    save()
    if manifest.synthetic:
        print("SYNTHETIC dataset: this exercises the loader and is not an evaluation result.")
    print("results:", target)
    return 0 if all(p["status"] == "scored" for p in report["programs"].values()) else 1
