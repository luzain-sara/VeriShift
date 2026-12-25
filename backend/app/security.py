"""Checks made before any request body is parsed.

Without VERISHIFT_API_TOKEN the API has no authentication, so it answers only this machine: the peer
must be a loopback address, the Host header a loopback name (which stops DNS rebinding) and a
state-changing request from a browser must come from a local page (which stops other websites from
posting to it). With a token, every /api request except health needs it instead. Bodies are
limited in both modes."""
import hmac
import ipaddress
import json
from urllib.parse import urlsplit

from .config import settings

LOCAL_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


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


def refusal(scope) -> tuple[int, str, str] | None:
    headers = {k.lower(): v.decode("latin-1") for k, v in scope["headers"]}
    method, path = scope["method"], scope["path"]
    if settings.api_token:
        if method == "OPTIONS" or not path.startswith("/api/") or path == "/api/health":
            return None
        supplied = headers.get(b"authorization", "")
        expected = f"Bearer {settings.api_token}"
        if not hmac.compare_digest(supplied.encode("utf-8", "replace"), expected.encode("utf-8")):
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
        if origin not in settings.cors_origins and _hostname(urlsplit(origin).netloc) not in allowed:
            return 403, "forbidden_origin", "requests from other web pages are refused"
    return None


async def _reply(send, status: int, code: str, message: str) -> None:
    body = json.dumps({"detail": {"code": code, "message": message}}).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class RequestGuard:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        problem = refusal(scope)
        if problem:
            return await _reply(send, *problem)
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
        pending = [early or {"type": "http.request", "body": b"".join(chunks), "more_body": False}]

        async def replay():
            return pending.pop() if pending else await receive()

        await self.app(scope, replay, send)
