"""Run one validated plan, step by step, in the existing sandbox. Datasets live only in this call's
memory and are seeded from the scenario inputs alone, so no run can read another run's outputs."""
import hashlib
import time
from typing import Callable

from ..executor import sandbox
from ..schemas import ExecResult, ExecStatus, Language, TestCase
from .model import Plan, Step

# A program that exits with one of these finished normally with that return code. Anything else is
# an abend: a crash (Python exits 1, a killed process 128+n) must never pass as a low return code.
RETURN_CODES = (0, 4, 8, 12, 16)
# For one whole run; the sandbox already limits each step.
MAX_RUN_CHARS = 20_000_000
MAX_RUN_SECONDS = 600
_CRASHED = ("Traceback (most recent call last)", "libcob: error", "libcob: /")
_OPS = {"GT": lambda a, b: a > b, "GE": lambda a, b: a >= b, "EQ": lambda a, b: a == b,
        "LT": lambda a, b: a < b, "LE": lambda a, b: a <= b, "NE": lambda a, b: a != b}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _bypass(step: Step, codes: dict[str, int], abended: bool) -> str | None:
    """Why JCL would not run this step, or None."""
    if abended and not (step.even or step.only):
        return "an earlier step of the job abended"
    if step.only and not abended:
        return "COND=ONLY and no earlier step abended"
    for test in step.cond:
        tested = [(test.step, codes[test.step])] if test.step in codes else \
                 [] if test.step else list(codes.items())
        for name, rc in tested:
            if _OPS[test.op](test.code, rc):
                return f"COND=({test.code},{test.op}{',' + test.step if test.step else ''}) " \
                       f"is true for {name} RC {rc}"
    return None


def _outcome(result: ExecResult, missing: list[str]) -> tuple[str, str | None]:
    if result.status == ExecStatus.infra_error:
        return "infra_error", "the sandbox could not run the step"
    if result.status == ExecStatus.compile_error:
        return "compile_error", "compilation failed"
    if result.status == ExecStatus.timeout:
        return "timeout", "the step exceeded its time limit"
    if result.exit_code not in RETURN_CODES or any(mark in result.stderr for mark in _CRASHED):
        return "abended", f"the program ended abnormally (exit code {result.exit_code})"
    if result.truncated or result.undecoded_sha256:
        return "invalid_output", "output was truncated or is not text"
    if missing:
        return "missing_output", "not written: " + ", ".join(missing)
    return "succeeded", None


def execute(plan: Plan, sources: dict[str, str], language: Language, inputs: dict[str, str],
            run_step: Callable[..., ExecResult] | None = None,
            on_step: Callable[[dict], None] | None = None) -> dict:
    """{status, steps, datasets}. `plan` must already have passed plan.validate, jobs in order."""
    run_step = run_step or sandbox.run_case
    datasets: dict[str, tuple[str, str]] = {dsn: (text, "scenario") for dsn, text in inputs.items()}
    records: list[dict] = []
    job_rc: dict[str, int | None] = {}  # highest RC; None: the job did not finish
    job_skipped: set[str] = set()       # skipped on a condition, not because something broke
    failed = infra = False
    produced, deadline = 0, time.monotonic() + MAX_RUN_SECONDS

    for job in plan.jobs:
        blocked = next(((a, "not_reached") for a in job.after if job_rc.get(a) is None and a not in job_skipped), None)
        condition = None
        if not blocked:
            for other in job.after:
                if other in job_skipped:
                    condition = f"job {other} was skipped"
                elif job_rc[other] > job.max_rc:
                    condition = f"job {other} ended with RC {job_rc[other]}, above max_rc {job.max_rc}"
        codes: dict[str, int] = {}
        abended = broken = False
        for step in job.steps:
            record = {"job": job.name, "step": step.name, "program": step.program, "state": None,
                      "reason": None, "rc": None, "exit_code": None, "duration_ms": 0, "stdout": "",
                      "stderr": "", "execution_mode": None, "image_id": None, "runtime_version": None,
                      "source_sha256": sha(sources[step.program]), "inputs": [], "outputs": []}
            records.append(record)
            if blocked:
                record.update(state="not_reached", reason=f"job {blocked[0]} did not finish")
            elif condition:
                record.update(state="skipped_condition", reason=condition)
            elif broken:
                record.update(state="not_reached", reason="an earlier step of this job did not finish")
            elif produced > MAX_RUN_CHARS or time.monotonic() > deadline:
                record.update(state="not_reached", reason="the run reached its total output or time limit")
                broken = True
                failed, infra = failed or produced > MAX_RUN_CHARS, infra or produced <= MAX_RUN_CHARS
            elif why := _bypass(step, codes, abended):
                record.update(state="not_reached" if why.startswith("an earlier") else "skipped_condition", reason=why)
            else:
                files, absent = {}, []
                for dd in step.dds:
                    if dd.mode == "out":
                        continue
                    if dd.inline is not None:
                        content, origin = dd.inline, "inline"
                    elif dd.dsn in datasets:
                        content, origin = datasets[dd.dsn]
                    elif dd.mode == "append":
                        content, origin = "", "new"
                    else:
                        absent.append(dd.dsn)
                        continue
                    files[dd.dd] = content
                    record["inputs"].append({"dd": dd.dd, "dsn": dd.dsn, "sha256": sha(content), "from": origin})
                if absent:
                    record.update(state="not_reached", reason="input was not produced: " + ", ".join(absent))
                    broken = failed = True
                else:
                    wanted = [d for d in step.dds if d.mode != "in"]
                    result = run_step(language, sources[step.program], TestCase(
                        id=f"{job.name}.{step.name}", files=files, output_files=[d.dd for d in wanted]),
                        bindings={d.dd: d.dd for d in step.dds})
                    missing = [d.dd for d in wanted if d.dd not in result.output_files]
                    state, reason = _outcome(result, missing)
                    record.update(state=state, reason=reason, exit_code=result.exit_code,
                                  rc=result.exit_code if state in ("succeeded", "invalid_output",
                                                                   "missing_output") else None,
                                  duration_ms=result.duration_ms, stdout=result.stdout, stderr=result.stderr,
                                  execution_mode=result.execution_mode, image_id=result.image_id,
                                  runtime_version=result.runtime_version)
                    produced += len(result.stdout) + len(result.stderr) + sum(map(len, result.output_files.values()))
                    if produced > MAX_RUN_CHARS:  # keep none of it, so the stored run stays bounded
                        state = "invalid_output"
                        record.update(state=state, reason="the run's total output limit was exceeded",
                                      stdout="", stderr="")
                        wanted = []
                    for dd in wanted:
                        if dd.dd in result.output_files:
                            content = result.output_files[dd.dd]
                            record["outputs"].append({"dd": dd.dd, "dsn": dd.dsn, "sha256": sha(content),
                                                      "content": content})
                    if state == "succeeded":
                        codes[step.name] = result.exit_code
                        for dd in step.dds:
                            if dd.dsn and dd.disposition == "delete":
                                datasets.pop(dd.dsn, None)
                            elif dd.mode != "in":
                                datasets[dd.dsn] = (result.output_files[dd.dd], f"{job.name}.{step.name}")
                    else:
                        failed, infra = failed or state != "infra_error", infra or state == "infra_error"
                        if state == "abended":
                            abended = True
                        else:
                            broken = True
            if on_step:
                on_step(record)
        if condition and not blocked:
            job_skipped.add(job.name)
        job_rc[job.name] = None if blocked or condition or abended or broken else max(codes.values(), default=0)
        for dsn in [d for d in datasets if d.startswith("&&")]:
            del datasets[dsn]  # temporary datasets end with their job

    status = "incomplete" if infra else "failed" if failed else "completed"
    return {"status": status, "steps": records,
            "datasets": {dsn: {"content": text, "sha256": sha(text), "from": origin}
                         for dsn, (text, origin) in sorted(datasets.items())}}
