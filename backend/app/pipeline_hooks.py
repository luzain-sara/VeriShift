"""Integration point for the verification pipeline (owned by Luzain).

The infrastructure never runs verification itself. When a candidate is edited,
it asks registered handlers to re-verify. If none is registered, callers are
told so honestly ("no_pipeline_registered") instead of pretending.

Usage from the pipeline package:
    from app.pipeline_hooks import register_reverify
    register_reverify(lambda run_id: my_pipeline.reverify(run_id))
Handlers run as FastAPI background tasks and should update the run via
db / PATCH /api/runs/{id} (status -> running -> completed|failed, progress, reports).
"""
from typing import Callable

from fastapi import BackgroundTasks

_handlers: list[Callable[[int], None]] = []


def register_reverify(fn: Callable[[int], None]) -> None:
    _handlers.append(fn)


def clear() -> None:  # for tests
    _handlers.clear()


def request_reverify(run_id: int, background: BackgroundTasks) -> str:
    if not _handlers:
        return "no_pipeline_registered"
    for fn in list(_handlers):
        background.add_task(fn, run_id)
    return "queued"
