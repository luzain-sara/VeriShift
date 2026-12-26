"""Requests to stop a modernization run. One backend process, so they are held in memory.

A request stops further work at the next stage or execution. A sandbox execution or Gemini
request already in flight is not terminated."""
import threading

_lock = threading.Lock()
_requested: set[int] = set()


def request(run_id: int) -> None:
    with _lock:
        _requested.add(run_id)


def clear(run_id: int) -> None:
    with _lock:
        _requested.discard(run_id)


def requested(run_id: int) -> bool:
    with _lock:
        return run_id in _requested
