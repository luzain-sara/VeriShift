"""The pipeline's RunStore (app/pipeline/contracts.py), on the API's own run handlers."""
import logging
import sqlite3

from .. import cancellation, db, usage_store
from ..pipeline.orchestration import PipelineConflict
from ..routers import runs
from ..schemas import Run, RunResultsUpdate, RunStatus

log = logging.getLogger(__name__)


class InputsChanged(PipelineConflict):
    """Someone replaced the Python or the test cases while the pipeline was working on the run."""


class SqliteRunStore:
    """Reads and writes go through the same code as GET and PATCH /api/runs/{id}, so report
    validation and status transitions are identical.

    Between begin() and settle(), every write also checks, in the same transaction, that the
    Python and the test cases are still the job's own (the core checks only between its reads
    and writes, so this closes that gap). One job at a time: used by the single worker thread."""

    def __init__(self) -> None:
        self._job: int | None = None
        self._source: str | None = None  # the Python this job read or wrote last
        self._suite: list | None = None   # likewise the test cases, as stored
        self._claimed = False            # the job has written something
        self._calls: list[dict] = []     # Gemini calls of the job, not yet stored

    def get(self, run_id: int) -> Run:
        return Run.model_validate(runs.get_run(run_id))

    def update(self, run_id: int, update: RunResultsUpdate) -> Run:
        mine = run_id == self._job
        stored: list[int] = []

        def usage(conn, row) -> None:  # same transaction: a finished run never lacks its usage
            conn.execute("SAVEPOINT ai_usage")
            try:
                usage_store.insert(conn, run_id, row["python_source"], self._calls)
                stored.append(len(self._calls))
            except sqlite3.Error as e:  # the results are still published; flush_usage() retries
                conn.execute("ROLLBACK TO ai_usage")
                log.warning("AI usage of run %s not stored (%s)", run_id, type(e).__name__)
            conn.execute("RELEASE ai_usage")

        finishing = mine and update.status in (RunStatus.completed, RunStatus.failed)
        row, _ = runs.apply_update(run_id, update, guard=self._check_source if mine else None,
                                  internal=True, alongside=usage if finishing and self._calls else None)
        if stored:
            del self._calls[:stored[0]]  # only once committed
        if mine:
            self._claimed = True
            self._source, self._suite = row["python_source"], row["test_cases"]
        return Run.model_validate(row)

    def _check_source(self, row: dict) -> None:
        if row["python_source"] != self._source or row["test_cases"] != self._suite:
            raise InputsChanged("the Python or test cases changed during the run; results discarded")

    def track_usage(self, calls: list[dict]) -> None:
        """The list the job's Gemini calls are collected into."""
        self._calls = calls

    def flush_usage(self, run_id: int) -> None:
        """Calls no finishing write stored, e.g. because the inputs changed during the job."""
        usage_store.replay()
        usage_store.save(run_id, self._source, self._calls)  # the job's own Python; needs no read
        self._calls.clear()

    def begin(self, run_id: int) -> Run:
        row = runs.get_run(run_id)
        self._job, self._source, self._suite, self._claimed = run_id, row["python_source"], row["test_cases"], False
        return Run.model_validate(row)

    def queued_action(self, run_id: int) -> str | None:
        with db.connect() as c:
            row = c.execute("SELECT queued_action FROM runs WHERE id = ?", (run_id,)).fetchone()
        return row["queued_action"] if row else None

    def waiting_verifications(self) -> list[int]:
        with db.connect() as c:
            rows = c.execute("SELECT id FROM runs WHERE queued_action = 'verify' AND status = ? ORDER BY id",
                             (RunStatus.pending.value,))
            return [row["id"] for row in rows]

    def cancel_requested(self, run_id: int) -> bool:
        return cancellation.requested(run_id)

    def settle(self, run_id: int, reason: str) -> bool:
        """After a job: make sure the run is not left pending or running. Returns True when the
        Python or the test cases were replaced meanwhile; results are cleared and it must be verified again."""
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = runs._get(c, run_id)
            changed = row["python_source"] != self._source or row["test_cases"] != self._suite
            stage = (row["progress"] or {}).get("stage")
            translated = row["status"] == RunStatus.pending.value and stage == "translated"  # done, by request
            reset = self._claimed and row["status"] == RunStatus.pending.value and not translated  # edited again
            unfinished = row["status"] in (RunStatus.pending.value, RunStatus.running.value) and not translated
            if changed or reset:
                runs._invalidate(c, run_id, "Inputs changed during verification; verifying them again")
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
        usage_store.replay()
        waiting = []
        for row in reversed(runs.list_runs()):
            if row["status"] == RunStatus.running.value:
                self.fail(row["id"], "Interrupted by a backend restart; no results were published.")
                log.warning("run %s was interrupted by a restart; marked failed", row["id"])
            elif row["status"] == RunStatus.pending.value and (row["progress"] or {}).get("stage") == "queued":
                waiting.append(row["id"])
        return waiting
