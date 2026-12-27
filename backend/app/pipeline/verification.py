"""Deterministic differential verification; all execution stays behind Executor."""
from __future__ import annotations

from itertools import zip_longest
from dataclasses import dataclass
from pathlib import PurePosixPath
import re

from app.reports import CaseComparison, ComparisonPolicy, OutputDiff, TestOrigin, VerificationReport
from app.schemas import ExecuteRequest, ExecuteResponse, ExecResult, ExecStatus, TestCase
from .contracts import Budget, BudgetExceeded, Executor, source_sha256


@dataclass(frozen=True)
class BatchExecutor:
    """Explicit opt-in ONLY for a backend with verified per-case batch isolation.

    Core requests promote multi-case COBOL to compile-once batch. Python/single-case
    requests retain their declared mode. The delegate owns all sandbox behavior.
    """
    execute: Executor

    def prepare(self, request: ExecuteRequest) -> ExecuteRequest:
        if request.language == 'cobol' and len(request.test_cases) > 1 and request.mode == 'isolated':
            return request.model_copy(update={'mode': 'batch'})
        return request

    def __call__(self, request: ExecuteRequest, *, budget: Budget) -> ExecuteResponse:
        return self.execute(request, budget=budget)


def _cases(cases: list[TestCase]) -> list[TestCase]:
    snapshots = [TestCase.model_validate(case.model_dump()) for case in cases]
    ids = [case.id for case in snapshots]
    if not ids or any(not identifier for identifier in ids) or len(ids) != len(set(ids)):
        raise ValueError("test IDs must be nonempty and unique")
    return snapshots


def _result(result: ExecResult) -> ExecResult:
    result = ExecResult.model_validate(result.model_dump())
    if result.duration_ms < 0:
        raise ValueError("execution duration cannot be negative")
    if result.status == ExecStatus.ok and result.exit_code not in (None, 0):
        raise ValueError("ok execution cannot have a nonzero exit code")
    if result.status == ExecStatus.runtime_error and result.exit_code == 0:
        raise ValueError("runtime_error cannot have a zero exit code")
    return result


def execute_checked(request: ExecuteRequest, *, execute: Executor, budget: Budget) -> ExecuteResponse:
    """Validate the injected boundary and avoid double-charging compliant executors.

    A real Executor owns atomic reservations. Missing-delta accounting is a compatibility
    fallback for sequential test doubles only, not concurrent production execution.
    """
    request = ExecuteRequest.model_validate(request.model_dump())
    if isinstance(execute, BatchExecutor):
        request = execute.prepare(request)
    _cases(request.test_cases)
    count = len(request.test_cases)
    before = budget.used.get("executions", 0)
    if before + count > budget.max_executions:
        raise BudgetExceeded("executions budget exhausted")
    limit = budget.timeout()
    if request.timeout_seconds is not None:
        limit = min(limit, request.timeout_seconds)
    request.timeout_seconds = limit
    dispatched = request.model_copy(deep=True)
    try:
        response = execute(request, budget=budget)
    finally:
        charged = budget.used.get("executions", 0) - before
        if charged < count:
            budget.reserve(executions=count - charged)
    if request != dispatched:
        raise ValueError("executor mutated the dispatched source, inputs or execution options")
    budget.remaining_seconds()
    response = ExecuteResponse.model_validate(response.model_dump())
    if response.language != request.language or response.mode != request.mode:
        raise ValueError("execution response language/mode differs from request")
    ids = [case.id for case in request.test_cases]
    if [result.test_case_id for result in response.results] != ids:
        raise ValueError("execution results must match unique requested IDs in order")
    response.results = [_result(result) for result in response.results]
    if len({result.execution_mode for result in response.results}) != 1:
        raise ValueError("mixed execution provenance")
    if response.mode == 'batch' and response.compile is None:
        raise ValueError('batch response requires compilation metadata')
    if response.compile and request.language == 'cobol' and response.compile.status == 'not_applicable':
        raise ValueError('COBOL batch compilation cannot be not_applicable')
    if response.mode == "isolated" and response.compile is not None:
        raise ValueError("isolated response cannot carry batch compilation metadata")
    if response.compile and response.compile.status not in {"ok", "not_applicable"}:
        if any(result.status.value != response.compile.status for result in response.results):
            raise ValueError("compile failure disagrees with execution results")
    return response


def _normalize(value: str, policy: ComparisonPolicy) -> tuple[str, list[str]]:
    applied = []
    if policy.exact:
        return value, applied
    for name in ("crlf_to_lf", "strip_trailing_spaces"):
        if name not in policy.allowed_normalizations:
            continue
        changed = value.replace("\r\n", "\n") if name == "crlf_to_lf" else re.sub(r" +(?=\r?$)", "", value, flags=re.MULTILINE)
        if changed != value:
            applied.append(name)
        value = changed
    return value, applied


def _text_diffs(channel: str, expected: str, actual: str) -> list[OutputDiff]:
    if expected == actual:
        return []
    return [OutputDiff(channel=channel, line=line, expected=left or "", actual=right or "")
            for line, (left, right) in enumerate(zip_longest(expected.splitlines(keepends=True),
                                                           actual.splitlines(keepends=True)), 1)
            if left != right]


def missing_outputs(declared: list[str], cobol: ExecResult, python: ExecResult) -> list[tuple[str, str]]:
    """(file name, who did not write it) for every required file that a finished side left out.
    Every declared output is required. A side that failed, timed out or was truncated proves nothing
    about what the program writes, so it is reported by its own status instead."""
    finished = {side: result.output_files for side, result in (("COBOL", cobol), ("Python", python))
                if result.status == ExecStatus.ok and not result.truncated}
    found = []
    for name in sorted({PurePosixPath(n).name for n in declared}):  # the names results are keyed by
        absent = [side for side, files in finished.items() if name not in files]
        if absent:
            found.append((name, " and ".join(absent)))
    return found


def _raw_diff(channel: str, cobol: ExecResult, python: ExecResult, shown: tuple[str, str]) -> list[OutputDiff] | None:
    """None when both sides' text preserves their bytes. Otherwise the raw bytes decide, unnormalized:
    equal text proves nothing when either side had to be decoded lossily."""
    left, right = ((r.undecoded_sha256 or {}).get(channel) for r in (cobol, python))
    if left is None and right is None:
        return None
    if left == right:
        return []
    expected, actual = (f"<not valid UTF-8; sha256 {digest}>" if digest else text
                        for digest, text in zip((left, right), shown))
    return [OutputDiff(channel=channel, expected=expected, actual=actual)]


def unrecorded_bytes(result: ExecResult) -> bool:
    """A result from before byte identity was recorded whose text may have lost bytes."""
    return result.undecoded_sha256 is None and any(
        "\ufffd" in text for text in (result.stdout, result.stderr, *result.output_files.values()))


def without_ambiguous_matches(report: VerificationReport) -> tuple[VerificationReport, list[str]]:
    """The report with each unprovable match shown as "unavailable", and those case ids."""
    changed = [c.test_case_id for c in report.cases
               if c.verdict == "match" and (unrecorded_bytes(c.cobol) or unrecorded_bytes(c.python))]
    if not changed:
        return report, []
    cases = [c.model_copy(update={"verdict": "unavailable"}) if c.test_case_id in changed else c
             for c in report.cases]
    return report.model_copy(update={"cases": cases, "matched": report.matched - len(changed),
                                     "errored": report.errored + len(changed)}), changed


def compare(cobol: ExecResult, python: ExecResult, *, origin: TestOrigin,
            policy: ComparisonPolicy, required: list[str] = ()) -> CaseComparison:
    """Compare exact observable channels, preserving both original results."""
    cobol, python = _result(cobol), _result(python)
    policy = ComparisonPolicy.model_validate(policy.model_dump())
    if cobol.test_case_id != python.test_case_id:
        raise ValueError("comparison result IDs differ")
    if cobol.execution_mode != python.execution_mode:
        raise ValueError("mixed execution provenance")
    differences: list[OutputDiff] = []
    applied: set[str] = set()
    for channel in ("stdout", "stderr"):
        raw = _raw_diff(channel, cobol, python, (getattr(cobol, channel), getattr(python, channel)))
        if raw is not None:
            differences.extend(raw)
            continue
        expected, first = _normalize(getattr(cobol, channel), policy)
        actual, second = _normalize(getattr(python, channel), policy)
        applied.update(first + second)
        differences.extend(_text_diffs(channel, expected, actual))
    if cobol.exit_code != python.exit_code:
        differences.append(OutputDiff(channel="exit_code", expected=str(cobol.exit_code), actual=str(python.exit_code)))
    unwritten = {name for name, who in missing_outputs(required, cobol, python) if who == "COBOL and Python"}
    for name in sorted(cobol.output_files.keys() | python.output_files.keys() | unwritten):
        if name not in cobol.output_files or name not in python.output_files:
            differences.append(OutputDiff(channel=f"file:{name}",
                expected=cobol.output_files.get(name, "<missing>"), actual=python.output_files.get(name, "<missing>")))
            continue
        raw = _raw_diff(f"file:{name}", cobol, python, (cobol.output_files[name], python.output_files[name]))
        if raw is not None:
            differences.extend(raw)
            continue
        expected, first = _normalize(cobol.output_files[name], policy)
        actual, second = _normalize(python.output_files[name], policy)
        applied.update(first + second)
        differences.extend(_text_diffs(f"file:{name}", expected, actual))
    if ExecStatus.infra_error in (cobol.status, python.status):
        verdict = "infra_error"
    elif cobol.truncated or python.truncated:
        verdict = "truncated"
    elif cobol.status != ExecStatus.ok:
        verdict = "cobol_error"
    elif python.status != ExecStatus.ok:
        verdict = "python_error"
    elif unwritten:
        verdict = "cobol_error"  # the reference produced nothing to compare the candidate against
    else:
        verdict = "mismatch" if differences else "match"
    if verdict == "match" and (unrecorded_bytes(cobol) or unrecorded_bytes(python)):
        verdict = "unavailable"  # different text means different bytes; equal text proves nothing here
    return CaseComparison(test_case_id=cobol.test_case_id, origin=origin, verdict=verdict,
                          cobol=cobol, python=python, diffs=differences,
                          normalizations_applied=sorted(applied))


def report_from_results(cobol_source: str, candidate: str, cases: list[TestCase], *,
                        cobol_results: list[ExecResult], python_results: list[ExecResult],
                        policy: ComparisonPolicy) -> VerificationReport:
    """Build a report from trusted execution snapshots, enabling explicit baseline reuse.

    Callers reusing results must bind them to identical sources, inputs and policy;
    a report alone does not contain enough input metadata to establish a safe cache.
    """
    policy = ComparisonPolicy.model_validate(policy.model_dump())
    cases = _cases(cases)
    ids = [case.id for case in cases]
    if [r.test_case_id for r in cobol_results] != ids or [r.test_case_id for r in python_results] != ids:
        raise ValueError("baseline/result IDs do not match cases in order")
    comparisons = [compare(cobol, python, origin=case.origin or "manual", policy=policy,
                           required=case.output_files)
                   for case, cobol, python in zip(cases, cobol_results, python_results)]
    modes = {r.execution_mode for case in comparisons for r in (case.cobol, case.python)}
    if len(modes) != 1:
        raise ValueError("mixed execution provenance")
    matched = sum(case.verdict == "match" for case in comparisons)
    mismatched = sum(case.verdict == "mismatch" for case in comparisons)
    return VerificationReport(execution_mode=modes.pop(), cobol_sha256=source_sha256(cobol_source),
                              candidate_sha256=source_sha256(candidate), policy=policy.model_copy(deep=True),
                              total=len(cases), matched=matched, mismatched=mismatched,
                              errored=len(cases) - matched - mismatched, cases=comparisons)


def verify(cobol_source: str, candidate: str, cases: list[TestCase], *, execute: Executor,
           policy: ComparisonPolicy, budget: Budget) -> VerificationReport:
    policy = ComparisonPolicy.model_validate(policy.model_dump())
    cases = _cases(cases)
    # Validate both requests before dispatching either implementation.
    original = ExecuteRequest(language="cobol", source=cobol_source, test_cases=cases)
    modern = ExecuteRequest(language="python", source=candidate, test_cases=cases)
    if budget.used.get("executions", 0) + 2 * len(cases) > budget.max_executions:
        raise BudgetExceeded("executions budget cannot cover differential verification")
    cobol = execute_checked(original, execute=execute, budget=budget)
    python = execute_checked(modern, execute=execute, budget=budget)
    report = report_from_results(cobol_source, candidate, cases, cobol_results=cobol.results,
                                 python_results=python.results, policy=policy)
    budget.remaining_seconds()
    return report
