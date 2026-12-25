"""Read-only client for the z/OSMF data set REST API, the interface Zowe itself uses.

The connection profile comes only from the server environment, so a client can never point the
backend at another host or see the credentials. Only datasets on the server's allowlist are
listed or read. TLS is always verified, redirects are refused (they would carry the credentials) and
response bodies from the mainframe are never copied into errors. Nothing is ever written."""
import base64
from dataclasses import dataclass
import json
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from ..config import settings
from .ingest import MAX_FILE_BYTES, MAX_FILES, MAX_TOTAL_BYTES, ImportRejected, validate_files

SOCKET_SECONDS = 20
IMPORT_SECONDS = 120
MAX_LIST = 500
MAX_JSON_BYTES = 2_000_000
_QUALIFIER = r"[A-Z#$@][A-Z0-9#$@-]{0,7}"
_DATASET = re.compile(rf"{_QUALIFIER}(\.{_QUALIFIER})*")
_MEMBER = re.compile(r"[A-Z#$@][A-Z0-9#$@]{0,7}")


class MainframeError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


@dataclass(frozen=True)
class Profile:
    url: str
    user: str
    password: str
    allowed: tuple[str, ...]
    ca_file: str

    @property
    def host(self) -> str:
        return urllib.parse.urlsplit(self.url).netloc


def dataset_name(value: str) -> str:
    name = value.upper()
    if len(name) > 44 or not _DATASET.fullmatch(name):
        raise MainframeError(422, "invalid_dataset", "not a valid dataset name")
    return name


def member_name(value: str) -> str:
    name = value.upper()
    if not _MEMBER.fullmatch(name):
        raise MainframeError(422, "invalid_member", "not a valid member name")
    return name


def profile() -> Profile:
    url = settings.zosmf_url.rstrip("/")
    allowed = tuple(p.upper() for p in settings.zosmf_allowed_datasets)
    parts = urllib.parse.urlsplit(url)
    missing = [name for name, value in (("VERISHIFT_ZOSMF_URL", url), ("VERISHIFT_ZOSMF_USER", settings.zosmf_user),
                                        ("VERISHIFT_ZOSMF_PASSWORD", settings.zosmf_password.get_secret_value()),
                                        ("VERISHIFT_ZOSMF_ALLOWED_DATASETS", allowed)) if not value]
    if missing:
        raise MainframeError(503, "mainframe_not_configured", "set " + ", ".join(missing))
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.query or parts.fragment:
        raise MainframeError(503, "mainframe_not_configured", "VERISHIFT_ZOSMF_URL must be a plain https URL")
    for pattern in allowed:
        base = pattern.removesuffix(".**")
        if not _DATASET.fullmatch(base):
            raise MainframeError(503, "mainframe_not_configured",
                                 "an allowlist entry must be a dataset name, optionally ending in .**")
    return Profile(url, settings.zosmf_user, settings.zosmf_password.get_secret_value(), allowed,
                   settings.zosmf_ca_file)


def is_allowed(dataset: str, allowed: tuple[str, ...]) -> bool:
    return any(dataset.startswith(p[:-2]) if p.endswith(".**") else dataset == p for p in allowed)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def open_url(request: urllib.request.Request, ca_file: str):
    """The only network call. Tests replace it."""
    context = ssl.create_default_context(cafile=ca_file or None)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), _NoRedirect)
    return opener.open(request, timeout=SOCKET_SECONDS)


def _get(connection: Profile, path: str, limit: int, headers: dict | None = None) -> bytes:
    token = base64.b64encode(f"{connection.user}:{connection.password}".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(connection.url + path, method="GET", headers={
        "Authorization": f"Basic {token}", "X-CSRF-ZOSMF-HEADER": "true", **(headers or {})})
    try:
        with open_url(request, connection.ca_file) as response:
            body = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise MainframeError(502, "mainframe_auth_failed", "z/OSMF rejected the configured credentials")
        if error.code in (403, 404):
            raise MainframeError(404, "mainframe_not_found", "not found, or not permitted for the configured user")
        raise MainframeError(502, "mainframe_error", f"z/OSMF answered with status {error.code}")
    except (TimeoutError, socket.timeout):
        raise MainframeError(504, "mainframe_timeout", "z/OSMF did not answer in time")
    except ssl.SSLError:
        raise MainframeError(502, "mainframe_tls_failed", "the z/OSMF certificate was not accepted")
    except (urllib.error.URLError, OSError, ValueError) as error:
        reason = getattr(error, "reason", None)
        if isinstance(reason, ssl.SSLError):
            raise MainframeError(502, "mainframe_tls_failed", "the z/OSMF certificate was not accepted")
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise MainframeError(504, "mainframe_timeout", "z/OSMF did not answer in time")
        raise MainframeError(502, "mainframe_unreachable", "z/OSMF could not be reached")
    if len(body) > limit:
        raise MainframeError(502, "mainframe_response_too_large", "the response exceeds the size limit")
    return body


def _items(connection: Profile, path: str, key: str) -> list[str]:
    body = _get(connection, path, MAX_JSON_BYTES, {"X-IBM-Max-Items": str(MAX_LIST)})
    try:
        names = [item[key] for item in json.loads(body)["items"]]
        if not all(isinstance(n, str) for n in names):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise MainframeError(502, "mainframe_error", "z/OSMF returned an unexpected document")
    return names


def list_datasets(connection: Profile) -> list[str]:
    found: set[str] = set()
    for pattern in connection.allowed:
        query = urllib.parse.urlencode({"dslevel": pattern})
        found.update(name for name in _items(connection, f"/zosmf/restfiles/ds?{query}", "dsname")
                     if is_allowed(name, connection.allowed))
    return sorted(found)


def _permitted(connection: Profile, dataset: str) -> str:
    name = dataset_name(dataset)
    if not is_allowed(name, connection.allowed):
        raise MainframeError(403, "dataset_not_allowed", "the dataset is not on the server allowlist")
    return name


def list_members(connection: Profile, dataset: str) -> list[str]:
    name = _permitted(connection, dataset)
    return _items(connection, f"/zosmf/restfiles/ds/{urllib.parse.quote(name, safe='.')}/member", "member")


def fetch_sources(connection: Profile, sources: list[tuple[str, list[str] | None, str]]) -> list[dict]:
    """sources: (dataset, members or None for all, "program" | "copybook"). Returns validated records."""
    wanted = []
    for dataset, members, kind in sources:
        name = _permitted(connection, dataset)
        names = list_members(connection, name) if members is None else members
        wanted.extend((name, member_name(m), ".cbl" if kind == "program" else ".cpy") for m in names)
        if len(wanted) > MAX_FILES:
            raise ImportRejected([{"path": None, "reason": f"more than {MAX_FILES} members; name the ones needed"}])
    deadline = time.monotonic() + IMPORT_SECONDS
    files, total = [], 0
    for dataset, member, suffix in wanted:
        if time.monotonic() > deadline:
            raise MainframeError(504, "mainframe_timeout", "the import did not finish in time")
        path = urllib.parse.quote(f"{dataset}({member})", safe=".()")
        body = _get(connection, f"/zosmf/restfiles/ds/{path}", MAX_FILE_BYTES, {"X-IBM-Data-Type": "text"})
        total += len(body)
        if total > MAX_TOTAL_BYTES:
            raise ImportRejected([{"path": None, "reason": f"import exceeds {MAX_TOTAL_BYTES} bytes in total"}])
        try:
            content = body.decode("utf-8")
        except UnicodeDecodeError:
            content = body.decode("latin-1")  # z/OSMF text conversion defaults to ISO8859-1
        files.append((f"{dataset}/{member}{suffix}", content))
    return validate_files(files)
