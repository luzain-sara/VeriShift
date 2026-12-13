"""Execution budget and Gemini gateway settings from VERISHIFT_* variables. A variable that is
not set keeps the pipeline's own default; a set but invalid one stops startup. Values are checked
by the pipeline's own constructors, so the accepted ranges are exactly its ranges."""
import os
from typing import Any

from ..pipeline.contracts import Budget
from ..pipeline.intelligence import GoogleGeminiGateway

BUDGET_FIELDS = {"max_api_calls": int, "max_tokens": int, "max_executions": int, "max_mutants": int,
                 "max_proposals": int, "max_repairs": int, "wall_seconds": float, "case_timeout": float}
GATEWAY_FIELDS = {"attempts": int, "request_seconds": float, "cache_size": int}


class ConfigurationError(RuntimeError):
    """A VERISHIFT_* variable has a value the pipeline cannot use."""


def _read(fields: dict[str, type], check) -> dict[str, Any]:
    values = {}
    for field, kind in fields.items():
        name = f"VERISHIFT_{field.upper()}"
        text = os.environ.get(name)
        if text is None:
            continue
        try:
            values[field] = kind(text)
            check(**{field: values[field]})
        except ValueError as e:
            wanted = "a whole number" if kind is int else "a number"
            reason = e if field in values else f"expected {wanted}"
            raise ConfigurationError(f"{name}={text!r} is invalid: {reason}") from None
    return values


def budget_settings() -> dict[str, Any]:
    return _read(BUDGET_FIELDS, Budget)


def gateway_settings() -> dict[str, Any]:
    # A stand-in model and client: only the arguments are checked, nothing is created or called.
    return _read(GATEWAY_FIELDS, lambda **kw: GoogleGeminiGateway(model="check", client=object(), **kw))
