"""Runs Luzain's pipeline inside the backend: run store, sandbox executor, Gemini gateway and
one worker thread. See docs/PIPELINE_INTEGRATION.md. Assumes ONE backend process per database.
Logs carry error types only: provider errors can contain source code or credentials."""
import logging
from functools import partial

from .. import pipeline_hooks
from ..pipeline.contracts import Budget
from ..pipeline.integration import PipelineService
from ..pipeline.intelligence import GoogleGeminiGateway, IntelligenceError
from .executor import SandboxExecutor
from .limits import ConfigurationError, budget_settings, gateway_settings
from .store import SqliteRunStore
from .worker import PipelineWorker

log = logging.getLogger(__name__)


class PipelineRuntime:
    def __init__(self, gateway: GoogleGeminiGateway | None, store: SqliteRunStore, budget: dict | None = None) -> None:
        self._gateway = gateway
        self.worker = PipelineWorker(
            PipelineService(store=store, gemini=gateway, execute=SandboxExecutor(),
                            budget_factory=partial(Budget, **(budget or {}))), store)  # a new budget per job

    def start(self, waiting: list[int]) -> None:
        for run_id in waiting:
            self.worker.submit(run_id)
        self.worker.start()
        pipeline_hooks.register_verify(self.worker.submit)
        if self._gateway is not None:  # without a model only stored code can be run again
            pipeline_hooks.register_initial(self.worker.submit)
            pipeline_hooks.register_reverify(self.worker.submit)

    def stop(self) -> None:
        pipeline_hooks.unregister(self.worker.submit)
        self.worker.stop()
        if self._gateway is not None:
            self._gateway.close()


def start_pipeline() -> PipelineRuntime | None:
    """Recovers runs left over from the last process, then starts the pipeline. Returns None when
    Gemini is not configured: the API still works and reports "no_pipeline_registered". Creating
    the gateway makes no Gemini request. Raises ConfigurationError, before touching any run, when a
    VERISHIFT_* budget or gateway variable is invalid."""
    budget, gateway_args = budget_settings(), gateway_settings()
    store = SqliteRunStore()
    waiting = store.recover()
    try:
        gateway = GoogleGeminiGateway(**gateway_args)
    except IntelligenceError as e:
        log.warning("verification pipeline disabled (%s error); it needs GEMINI_MODEL, GEMINI_API_KEY "
                    "and backend/requirements-core.txt", e.code)
        for run_id in waiting:
            if store.queued_action(run_id) != "verify":  # those resume in start_verifier()
                store.fail(run_id, "The verification pipeline is not configured, so this run could not start.")
        return None
    runtime = PipelineRuntime(gateway, store, budget)
    runtime.start(waiting)
    return runtime


def start_verifier() -> PipelineRuntime:
    """Without Gemini: a worker that only re-verifies stored candidates, resuming queued requests."""
    store = SqliteRunStore()
    runtime = PipelineRuntime(None, store, budget_settings())
    runtime.start(store.waiting_verifications())
    return runtime
