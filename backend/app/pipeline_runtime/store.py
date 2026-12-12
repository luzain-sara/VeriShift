"""The pipeline's RunStore (app/pipeline/contracts.py), on the API's own run handlers."""
import logging

from .. import db
from ..pipeline.orchestration import PipelineConflict
from ..routers import runs
from ..schemas import Run, RunResultsUpdate, RunStatus

log = logging.getLogger(__name__)


class SourceChanged(PipelineConflict):
    """Someone replaced the Python while the pipeline was working on the run."""


class SqliteRunStore:
    """Reads and writes go through the same code as GET and PATCH /api/runs/{id}, so report
    validation and status transitions are identical.

    Between begin() and settle(), every write also checks, in the same transaction, that the
    Python is still the job's own. One job at a time: used by the single worker thread."""

    def __init__(self) -> None:
        self._job: int | None = None
        self._source: str | None = None  # the Python this job read or wrote last
        self._claimed = False            # the job has written something

    def get(self, run_id: int) -> Run:
        return Run.model_validate(runs.get_run(run_id))

    def update(self, run_id: int, update: RunResultsUpdate) -> Run:
        mine = run_id == self._job
        row, _ = runs.apply_update(run_id, update, guard=self._check_source if mine else None)
        if mine:
            self._claimed = True
            self._source = row["python_source"]
        return Run.model_validate(row)

    def _check_source(self, row: dict) -> None:
        if row["python_source"] != self._source:
            raise SourceChanged("the Python changed during the run; results discarded")

    def begin(self, run_id: int) -> Run:
        run = self.get(run_id)
        self._job, self._source, self._claimed = run_id, run.python_source, False
        return run

    def settle(self, run_id: int, reason: str) -> bool:
        """After a job: make sure the run is not left pending or running. Returns True when the
        Python was replaced meanwhile; its results are cleared and it must be verified again."""
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = runs._get(c, run_id)
            changed = row["python_source"] != self._source
            reset = self._claimed and row["status"] == RunStatus.pending.value  # edited again
            unfinished = row["status"] in (RunStatus.pending.value, RunStatus.running.value)
            if changed or reset:
                runs._invalidate(c, run_id, "Python changed during verification; verifying the new code")
        self._job = None
        if changed or reset:
            return True
        if unfinished:
            self.fail(run_id, f"Pipeline stopped ({reason}); no results were published.")
        return False

    def fail(self, run_id: int, message: str) -> None:
        progress = self.get(run_id).progress
        self.update(run_id, RunResultsUpdate(status=RunStatus.failed, progress={
            "stage": progress.stage if progress else "starting", "message": message}))

    def recover(self) -> list[int]:
        """Startup: no job survives a restart. Fails runs left running, and returns the runs
        that were still waiting, oldest first."""
        waiting = []
        for row in reversed(runs.list_runs()):
            if row["status"] == RunStatus.running.value:
                self.fail(row["id"], "Interrupted by a backend restart; no results were published.")
                log.warning("run %s was interrupted by a restart; marked failed", row["id"])
            elif row["status"] == RunStatus.pending.value and (row["progress"] or {}).get("stage") == "queued":
                waiting.append(row["id"])
        return waiting
