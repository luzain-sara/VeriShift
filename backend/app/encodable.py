"""Values that Python's JSON parser accepts but the API cannot give back.

An unpaired surrogate ("\\ud800") cannot be encoded as UTF-8, and NaN or infinity are not JSON. Once
such a value is stored, every response that includes it fails, including list routes."""
import json
import math
import re

_SURROGATE_ESCAPE = re.compile(rb"\\u[dD][89a-fA-F]")


class _NotFinite(Exception):
    pass


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise _NotFinite
    return value


def _reject(_: str):
    raise _NotFinite


def has_unencodable(value) -> bool:
    """True when any string in a parsed JSON value cannot be UTF-8 or a number is not finite."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            try:
                item.encode("utf-8")
            except UnicodeEncodeError:
                return True
        elif isinstance(item, float):
            if not math.isfinite(item):
                return True
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
    return False


def _without_import_text(value):
    """The import route reports a bad path or content per file, so those strings are left to it.
    Only complete entries: an invalid one would be echoed back by request validation."""
    if not isinstance(value, dict) or not isinstance(value.get("files"), list):
        return value
    return value | {"files": [None if isinstance(f, dict) and isinstance(f.get("path"), str)
                              and isinstance(f.get("content"), str) and set(f) <= {"path", "content"} else f
                              for f in value["files"]]}


def body_problem(body: bytes, *, import_files: bool = False) -> str | None:
    """Why a request body is refused, or None. Malformed JSON is left to the route to report."""
    if not body:
        return None
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "the body is not UTF-8"
    if "\x00" in text:  # never valid in JSON; the parser would otherwise read UTF-16 or UTF-32
        return "the body contains a NUL byte"
    try:
        value = json.loads(text, parse_float=_finite, parse_constant=_reject)
    except _NotFinite:
        return "NaN and infinite numbers are not accepted"
    except (ValueError, RecursionError):
        return None
    if _SURROGATE_ESCAPE.search(body) and has_unencodable(_without_import_text(value) if import_files else value):
        return "a string contains an unpaired surrogate"
    return None
