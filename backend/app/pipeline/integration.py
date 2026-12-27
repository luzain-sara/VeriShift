"""Dependency-bound backend callbacks; no FastAPI registration or sandbox internals."""
from collections.abc import Callable

from app.reports import EvidenceReport
from .contracts import Budget, Executor, GeminiGateway, RunStore
from .orchestration import initial_modernization, reverify_candidate, translate_candidate, verify_candidate


class PipelineService:
    """Reuse the gateway cache; create a fresh shared budget for each scheduled attempt."""
    def __init__(self, *, store: RunStore, gemini: GeminiGateway, execute: Executor,
                 budget_factory: Callable[[], Budget] = Budget) -> None:
        self.store = store
        self.gemini = gemini
        self.execute = execute
        self.budget_factory = budget_factory

    def initial_modernization(self, run_id: int) -> EvidenceReport:
        return initial_modernization(run_id, store=self.store, gemini=self.gemini,
                                     execute=self.execute, budget=self.budget_factory())

    def reverify_candidate(self, run_id: int) -> EvidenceReport:
        return reverify_candidate(run_id, store=self.store, gemini=self.gemini,
                                  execute=self.execute, budget=self.budget_factory())

    def on_verify_only(self, run_id: int) -> None:
        verify_candidate(run_id, store=self.store, execute=self.execute, budget=self.budget_factory())

    def on_translate(self, run_id: int) -> None:
        translate_candidate(run_id, store=self.store, gemini=self.gemini, budget=self.budget_factory())

    def on_initial_run(self, run_id: int) -> None:
        """Sync background callback: evidence is persisted, not returned to HTTP callers."""
        self.initial_modernization(run_id)

    def on_candidate_edit(self, run_id: int) -> None:
        """Matches register_reverify's Callable[[int], None] contract."""
        self.reverify_candidate(run_id)
