"""What each Gemini request used, as reported by the provider. Prompts and keys are never kept.

A caller collects the calls made while it works; the gateway reports into the active collection."""
from contextlib import contextmanager
from contextvars import ContextVar
import os

_calls: ContextVar[list | None] = ContextVar("gemini_calls", default=None)
_OPERATIONS = {"Modernization": "translation", "QuotedModernization": "translation", "LinkedModernization": "translation",
               "AnchorCorrection": "translation", "TestProposals": "test_generation",
               "RepairSuggestion": "repair", "ContractSuggestions": "contract_suggestion"}


@contextmanager
def collect():
    calls: list[dict] = []
    token = _calls.set(calls)
    try:
        yield calls
    finally:
        _calls.reset(token)


def _count(metadata, name) -> int | None:
    value = getattr(metadata, name, None)
    return value if type(value) is int and value >= 0 else None


def _cost(input_tokens, output_tokens, thought_tokens) -> float | None:
    """Only from prices the operator configured, and only when both counts were reported."""
    try:
        prices = [float(os.environ[f"VERISHIFT_GEMINI_{side}_USD_PER_MTOK"]) for side in ("INPUT", "OUTPUT")]
    except (KeyError, ValueError):
        return None
    if input_tokens is None or output_tokens is None or not all(0 <= p < 1e6 for p in prices):
        return None
    billed = output_tokens + (thought_tokens or 0)  # thinking tokens are billed as output
    return round((input_tokens * prices[0] + billed * prices[1]) / 1_000_000, 8)


def record(schema_name: str, model: str, *, duration_ms: int, retries: int, outcome: str, response=None) -> None:
    calls = _calls.get()
    if calls is None:
        return
    metadata = getattr(response, "usage_metadata", None)
    served = getattr(response, "model_version", None)
    input_tokens, output_tokens = _count(metadata, "prompt_token_count"), _count(metadata, "candidates_token_count")
    calls.append({"operation": _OPERATIONS.get(schema_name, "other"), "requested_model": model,
                  "model": served if isinstance(served, str) else None, "duration_ms": duration_ms,
                  "input_tokens": input_tokens, "output_tokens": output_tokens,
                  "total_tokens": _count(metadata, "total_token_count"), "retries": retries, "outcome": outcome,
                  "estimated_cost_usd": _cost(input_tokens, output_tokens,
                                              _count(metadata, "thoughts_token_count"))})
