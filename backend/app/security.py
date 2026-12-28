"""Checks made before any request body is parsed.

Without VERISHIFT_API_TOKEN the API has no authentication, so it answers only this machine: the peer
must be a loopback address, the Host header a loopback name (which stops DNS rebinding) and a
state-changing request from a browser must come from a local page (which stops other websites from
posting to it). With a token, every request except health and the API documentation needs it
instead. In both modes bodies are limited in size, must be UTF-8, and JSON may not carry values that
could be stored but never serialized again (unpaired surrogates, NaN, infinity)."""
import hmac
import ipaddress
from collections import deque
import json
import os
import threading
import time
import re
from urllib.parse import urlsplit

from .config import settings
from .encodable import body_problem

LOCAL_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Served without the token. Everything else needs it, whatever prefix it is mounted under.
PUBLIC_PATHS = frozenset({"/api/health", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})


def _hostname(value: str) -> str:
    try:
        return (urlsplit(f"//{value}").hostname or "").lower()
    except ValueError:
        return ""


def _peer_address(scope):
    """The peer's IP, or None when there is no network peer (unix socket, in-process test client)."""
    client = scope.get("client")
    try:
        return ipaddress.ip_address(client[0].split("%")[0]) if client else None
    except ValueError:
        return None


_IMPORT_PATH = re.compile(r"/api/projects/[0-9]+/import")


def _route_path(scope) -> str:
    """The path the router will match: under `--root-path` scope["path"] starts with that prefix."""
    path, root = scope["path"], scope.get("root_path", "")
    if root and (path == root or path.startswith(root.rstrip("/") + "/")):
        return path[len(root.rstrip("/")):] or "/"
    return path


def _origin_host(origin: str) -> str:
    try:
        return _hostname(urlsplit(origin).netloc)
    except ValueError:
        return ""


def refusal(scope) -> tuple[int, str, str] | None:
    headers = {k.lower(): v.decode("latin-1") for k, v in scope["headers"]}
    method, path = scope["method"], _route_path(scope)
    if settings.api_token:
        if method == "OPTIONS" or path in PUBLIC_PATHS:
            return None
        supplied = headers.get(b"authorization", "")
        expected = f"Bearer {settings.api_token}"  # header bytes were read as latin-1: compare the raw bytes
        if not hmac.compare_digest(supplied.encode("latin-1"), expected.encode("utf-8")):
            return 401, "unauthorized", "a valid bearer token is required"
        return None

    peer = _peer_address(scope)
    if peer is None:
        return None
    if not (peer.is_loopback or getattr(peer, "ipv4_mapped", None) and peer.ipv4_mapped.is_loopback):
        return 403, "forbidden_client", "without VERISHIFT_API_TOKEN only local requests are answered"
    allowed = LOCAL_NAMES | {h.lower() for h in settings.allowed_hosts}
    if _hostname(headers.get(b"host", "")) not in allowed:
        return 403, "forbidden_host", "the Host header is not a local name"
    origin = headers.get(b"origin")
    if method not in SAFE_METHODS and origin is not None:
        if origin not in settings.cors_origins and _origin_host(origin) not in allowed:
            return 403, "forbidden_origin", "requests from other web pages are refused"
    return None


async def _reply(send, status: int, code: str, message: str, extra: list | None = None) -> None:
    body = json.dumps({"detail": {"code": code, "message": message}}).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *(extra or [])]})
    await send({"type": "http.response.body", "body": body})


# Operations that spend Gemini quota or download and store a source tree.
_EXPENSIVE = re.compile(r"/api/(runs|execute|runs/\d+/(repair-proposals|contract-proposals|reverify|translate)|"
                        r"projects/\d+/(import|import-git|import-zosmf)|"
                        r"deployments/\d+/(approve|executions)|mainframe/jobs|workflow-runs|"
                        r"projects/\d+/workflow-modernizations)")
_WINDOW = 60.0


class RateLimiter:
    """Sliding one-minute window per client address, in this process only.
    Off unless VERISHIFT_RATE_LIMIT_PER_MINUTE is a positive number."""

    def __init__(self) -> None:
        self._seen: dict[str, deque] = {}
        self._lock = threading.Lock()

    def retry_after(self, scope) -> int | None:
        try:
            limit = int(os.environ.get("VERISHIFT_RATE_LIMIT_PER_MINUTE", "0"))
        except ValueError:
            return None
        if limit <= 0 or scope["method"] != "POST" or not _EXPENSIVE.fullmatch(_route_path(scope).rstrip("/")):
            return None
        client = (scope.get("client") or ("",))[0]
        now = time.monotonic()
        with self._lock:
            for key in [k for k, times in self._seen.items() if now - times[-1] >= _WINDOW]:
                del self._seen[key]
            times = self._seen.setdefault(client, deque())
            while times and now - times[0] >= _WINDOW:
                times.popleft()
            if len(times) >= limit:
                return max(1, int(_WINDOW - (now - times[0])) + 1)
            times.append(now)
        return None


class RequestGuard:
    def __init__(self, app) -> None:
        self.app = app
        self.limiter = RateLimiter()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        problem = refusal(scope)
        if problem:
            return await _reply(send, *problem)
        wait = self.limiter.retry_after(scope)
        if wait:
            return await _reply(send, 429, "rate_limited", "too many requests; try again later",
                                [(b"retry-after", str(wait).encode())])
        limit = settings.max_body_bytes
        too_large = (413, "request_too_large", f"the request body exceeds {limit} bytes")
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            return await _reply(send, *too_large)
        # Read at most `limit` bytes ourselves, so an undeclared or false length cannot grow memory.
        chunks, size, more, early = [], 0, True, None
        while more:
            message = await receive()
            if message["type"] != "http.request":
                early = message  # the client went away
                break
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > limit:
                return await _reply(send, *too_large)
            chunks.append(chunk)
            more = message.get("more_body", False)
        body = b"".join(chunks)
        problem = None if early else body_problem(body, import_files=bool(_IMPORT_PATH.fullmatch(_route_path(scope))))
        if problem:
            return await _reply(send, 422, "invalid_body", problem)
        pending = [early or {"type": "http.request", "body": body, "more_body": False}]

        async def replay():
            return pending.pop() if pending else await receive()

        await self.app(scope, replay, send)
