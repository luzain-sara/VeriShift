"""One background thread that runs pipeline jobs in order."""
import logging
import threading
from collections import OrderedDict

from .. import cancellation
from ..pipeline import usage
from ..pipeline.integration import PipelineService
from ..schemas import RunStatus
from .store import SqliteRunStore

log = logging.getLogger(__name__)

STOP_SECONDS = 5.0  # how long shutdown waits for the current job


class PipelineWorker:
    """A second job waits instead of being rejected. A run waits at most once, and what to do is
    decided from the stored run when its turn comes, so the latest edit is always used."""

    def __init__(self, service: PipelineService, store: SqliteRunStore) -> None:
        self._service, self._store = service, store
        self._waiting: OrderedDict[int, None] = OrderedDict()
        self._wake = threading.Condition()
        self._stopping = False
        self._thread = threading.Thread(target=self._loop, name="verishift-pipeline", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Start no further jobs. Waiting runs stay queued in the database and resume at the next
        startup; a job still running after STOP_SECONDS is marked failed then."""
        with self._wake:
            self._stopping = True
            self._wake.notify()
        self._thread.join(STOP_SECONDS)

    def submit(self, run_id: int) -> None:
        with self._wake:
            self._waiting[run_id] = None
            self._wake.notify()

    def _loop(self) -> None:
        while True:
            with self._wake:
                self._wake.wait_for(lambda: self._waiting or self._stopping)
                if self._stopping:
                    return
                run_id, _ = self._waiting.popitem(last=False)
            try:
                self._run(run_id)
            except Exception as e:  # noqa: BLE001 - one bad job must not stop the worker
                log.error("pipeline job for run %s could not be recorded (%s)", run_id, type(e).__name__)

    def _run(self, run_id: int) -> None:
        cancellation.clear(run_id)  # a request for an earlier job does not apply to this one
        run = self._store.begin(run_id)
        if run.status != RunStatus.pending:
            log.info("run %s skipped: it is %s, not waiting", run_id, run.status.value)
            return
        reason = "unfinished"
        action = self._store.queued_action(run_id)
        verify_only = self._service.gemini is None or action == "verify"
        translate_only = action == "translate" and self._service.gemini is not None and run.python_source is None
        if verify_only and run.python_source is None:
            self._reject(run_id, "This run has no Python candidate, and translating it needs Gemini.")
        elif not run.test_cases and not translate_only:
            self._reject(run_id, "This run has no test cases. Add at least one, then save the candidate again.")
        elif run.python_source is not None and not run.python_source.strip():
            self._reject(run_id, "The Python candidate is empty, so there is nothing to verify.")
        else:
            job = (self._service.on_translate if translate_only else
                   self._service.on_verify_only if verify_only else
                   self._service.on_initial_run if run.python_source is None else self._service.on_candidate_edit)
            try:
                with usage.collect() as calls:
                    self._store.track_usage(calls)
                    try:
                        job(run_id)
                    finally:
                        self._store.flush_usage(run_id)
            except Exception as e:  # noqa: BLE001 - type only: messages can contain source or secrets
                reason = type(e).__name__
                log.warning("pipeline job for run %s stopped (%s)", run_id, reason)
        cancellation.clear(run_id)
        if self._store.settle(run_id, reason):
            self.submit(run_id)

    def _reject(self, run_id: int, message: str) -> None:
        try:
            self._store.fail(run_id, message)
        except Exception as e:  # noqa: BLE001 - e.g. edited this instant; settle() decides
            log.warning("run %s not rejected (%s)", run_id, type(e).__name__)
