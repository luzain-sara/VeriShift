"""Structured errors for v2 routes: {"detail": {"code": ..., "message": ..., ...}}.
Existing v1 errors keep their string details."""
from fastapi import HTTPException


def api_error(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message, **extra})
