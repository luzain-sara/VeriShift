"""Integration point between the API and the verification pipeline.

The routers never run verification themselves. When a run is created with test cases, or
its candidate is edited, they ask the registered handlers to act. If none is registered,
callers are told so honestly ("no_pipeline_registered") instead of pretending.

app/pipeline_runtime/ registers its queue here at startup. Handlers run as FastAPI
background tasks, after the response is sent and the run is committed.
"""
from typing import Callable

from fastapi import BackgroundTasks

_handlers: list[Callable[[int], None]] = []          # reverify an existing candidate
_initial_handlers: list[Callable[[int], None]] = []  # start a newly created run
_verify_handlers: list[Callable[[int], None]] = []   # re-run what is stored; needs no model


def register_reverify(fn: Callable[[int], None]) -> None:
    if fn not in _handlers:
        _handlers.append(fn)


def register_initial(fn: Callable[[int], None]) -> None:
    if fn not in _initial_handlers:
        _initial_handlers.append(fn)


def register_verify(fn: Callable[[int], None]) -> None:
    if fn not in _verify_handlers:
        _verify_handlers.append(fn)


def can_verify() -> bool:
    return bool(_verify_handlers)


def can_reverify() -> bool:
    return bool(_handlers)


def can_translate() -> bool:
    return bool(_initial_handlers)


def request_verify(run_id: int, background: BackgroundTasks) -> str:
    return _request(_verify_handlers, run_id, background)


def unregister(fn: Callable[[int], None]) -> None:
    for handlers in (_handlers, _initial_handlers, _verify_handlers):
        if fn in handlers:
            handlers.remove(fn)


def clear() -> None:  # for tests
    _handlers.clear()
    _initial_handlers.clear()
    _verify_handlers.clear()


def request_reverify(run_id: int, background: BackgroundTasks) -> str:
    return _request(_handlers, run_id, background)


def request_initial(run_id: int, background: BackgroundTasks) -> str:
    return _request(_initial_handlers, run_id, background)


def _request(handlers: list[Callable[[int], None]], run_id: int, background: BackgroundTasks) -> str:
    if not handlers:
        return "no_pipeline_registered"
    for fn in list(handlers):
        background.add_task(fn, run_id)
    return "queued"
