"""Runs the intelligence translator (pipeline.workflow.translate_workflow) for a queued workflow run,
stores the candidate on that run, then hands the run to the normal runner for its Python preview."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor

from ..pipeline import usage
from ..pipeline.contracts import Budget, BudgetExceeded
from ..pipeline.intelligence import GoogleGeminiGateway, IntelligenceError
from ..pipeline.workflow import PreparedWorkflow, WorkflowRejected, translate_workflow, validate_plan
from ..pipeline.workflow_contracts import canonical_sha256
from ..pipeline_runtime.limits import budget_settings, gateway_settings
from . import runner

log = logging.getLogger(__name__)
# Separate from the sandbox worker: a slow model call must not hold up runs of existing candidates.
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="modernize")
_cache: dict = {}  # identical source, context, prompt version and model are translated once per process
MAX_CACHED = 100
# Gemini answered, but not with something that can be run. Everything else is infrastructure.
_BAD_OUTPUT = {"candidate_syntax", "candidate_protocol", "candidate_dependency", "candidate_datasets",
               "source_mapping", "invalid_response", "token_overrun", "translation_rejected"}


def gateway_factory():
    """Replaced by tests. Creating the gateway makes no request."""
    return GoogleGeminiGateway(**gateway_settings())


def submit(run_id: int, prepared: PreparedWorkflow, gateway) -> None:
    _worker.submit(_translate, run_id, prepared, gateway)


def _failure(error: Exception) -> tuple[str, list[str]]:
    """error_code and messages that are safe to store: no provider text, source or credentials."""
    if isinstance(error, WorkflowRejected):
        return "translation_rejected", list(error.problems)[:20]
    if isinstance(error, BudgetExceeded):
        return "budget_exceeded", ["The model call budget for this program was used up."]
    if isinstance(error, IntelligenceError):
        detail = getattr(error, "detail", "")
        code = {"quota": "gemini_quota", "transient": "gemini_transient", "configuration": "gemini_unavailable",
                "dependency": "gemini_unavailable", "input_budget": "budget_exceeded"}.get(error.code, error.code)
        if error.code == "api_failure":
            code = "gemini_auth" if "API key" in detail else "gemini_request_failed"
        return code, [m for m in (str(error), detail) if m]
    return "internal_error", []


def _translate(run_id: int, prepared: PreparedWorkflow, gateway) -> None:
    calls: list = []
    try:
        runner.update(run_id, status="running", stage="translating")
        if len(_cache) > MAX_CACHED:
            _cache.clear()
        settings = budget_settings()
        try:
            with usage.collect() as calls:
                candidate = translate_workflow(prepared, gemini=gateway,
                                               budget_factory=lambda: Budget(**settings), cache=_cache)
        finally:
            runner.update(run_id, ai_calls=json.dumps(calls))  # failed calls may be billed too
        validate_plan(prepared.graph, candidate.plan)
        if {m.program for m in candidate.modules} != {p.program for p in prepared.programs}:
            raise WorkflowRejected(["the translation has no module for every program"])
        runner.update(run_id, candidate=candidate.model_dump_json(), candidate_sha256=candidate.candidate_sha256,
                      plan_sha256=canonical_sha256(candidate.plan), stage="executing")
        runner.submit(run_id, expected="running")
    except Exception as error:
        code, problems = _failure(error)
        log.warning("modernization %s failed: %s (%s)", run_id, code, type(error).__name__)
        try:
            runner.update(run_id, status="failed" if code in _BAD_OUTPUT else "incomplete", stage="finished",
                          error_code=code, problems=json.dumps(problems), finished_at=runner.db.now())
        except Exception as failed:  # the next start marks the run interrupted
            log.error("modernization %s could not be saved: %s", run_id, type(failed).__name__)
    finally:
        close = getattr(gateway, "close", None)
        if close:
            close()
