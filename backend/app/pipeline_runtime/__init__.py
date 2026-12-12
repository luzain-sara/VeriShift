"""Runs Luzain's pipeline inside the backend: run store, sandbox executor, Gemini gateway and
one worker thread. See docs/PIPELINE_INTEGRATION.md. Assumes ONE backend process per database.
Logs carry error types only: provider errors can contain source code or credentials."""
import logging

from .. import pipeline_hooks
from ..pipeline.integration import PipelineService
from ..pipeline.intelligence import GoogleGeminiGateway, IntelligenceError
from .executor import SandboxExecutor
from .store import SqliteRunStore
from .worker import PipelineWorker

log = logging.getLogger(__name__)


class PipelineRuntime:
    def __init__(self, gateway: GoogleGeminiGateway, store: SqliteRunStore) -> None:
        self._gateway = gateway
        self.worker = PipelineWorker(
            PipelineService(store=store, gemini=gateway, execute=SandboxExecutor()), store)

    def start(self, waiting: list[int]) -> None:
        for run_id in waiting:
            self.worker.submit(run_id)
        self.worker.start()
        pipeline_hooks.register_initial(self.worker.submit)
        pipeline_hooks.register_reverify(self.worker.submit)

    def stop(self) -> None:
        pipeline_hooks.unregister(self.worker.submit)
        self.worker.stop()
        self._gateway.close()


def start_pipeline() -> PipelineRuntime | None:
    """Recovers runs left over from the last process, then starts the pipeline. Returns None when
    Gemini is not configured: the API still works and reports "no_pipeline_registered". Creating
    the gateway makes no Gemini request."""
    store = SqliteRunStore()
    waiting = store.recover()
    try:
        gateway = GoogleGeminiGateway()
    except IntelligenceError as e:
        log.warning("verification pipeline disabled (%s error); it needs GEMINI_MODEL, GEMINI_API_KEY "
                    "and backend/requirements-core.txt", e.code)
        for run_id in waiting:
            store.fail(run_id, "The verification pipeline is not configured, so this run could not start.")
        return None
    runtime = PipelineRuntime(gateway, store)
    runtime.start(waiting)
    return runtime
