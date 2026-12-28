"""Read-only client for the z/OSMF data set REST API, the interface Zowe itself uses.

The connection profile comes only from the server environment, so a client can never point the
backend at another host or see the credentials. Only datasets on the server's allowlist are
listed or read. TLS is always verified, redirects are refused (they would carry the credentials) and
response bodies from the mainframe are never copied into errors. Nothing is ever written."""
import base64
from dataclasses import dataclass, field
import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from ..config import settings
from .dependencies import copy_candidates, scan
from .ingest import MAX_FILE_BYTES, MAX_FILES, MAX_TOTAL_BYTES, ImportRejected, validate_files
from .net import read_limited

SOCKET_SECONDS = 20
IMPORT_SECONDS = 120
MAX_LIST = 500
MAX_JSON_BYTES = 2_000_000
MAX_FRAMED_BYTES = 1_000_000   # record mode: the data plus a 4-byte length per record
_QUALIFIER = r"[A-Z#$@][A-Z0-9#$@-]{0,7}"
_DATASET = re.compile(rf"{_QUALIFIER}(\.{_QUALIFIER})*")
_MEMBER = re.compile(r"[A-Z#$@][A-Z0-9#$@]{0,7}")
_ENCODING = re.compile(r"IBM-[0-9]{2,5}")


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
    provider: str = "zosmf"  # "zowe": url and password are the local adapter's and its service token
    upstream: list = field(default_factory=list)  # zowe: the mainframe host the adapter reported

    @property
    def host(self) -> str:
        return urllib.parse.urlsplit(self.url).netloc

    @property
    def origin(self) -> str:
        """Where imported members came from, for their provenance."""
        return f"{self.provider}://{self.upstream[0] if self.upstream else self.host}"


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


def _allowlist() -> tuple[str, ...]:
    allowed = tuple(p.upper() for p in settings.zosmf_allowed_datasets)
    for pattern in allowed:
        if not _DATASET.fullmatch(pattern.removesuffix(".**")):
            raise MainframeError(503, "mainframe_not_configured",
                                 "an allowlist entry must be a dataset name, optionally ending in .**")
    return allowed


def _zowe_profile() -> Profile:
    from . import zowe
    token = settings.zowe_adapter_token.get_secret_value()
    missing = [name for name, value in (("VERISHIFT_ZOWE_ADAPTER_TOKEN", token),
                                        ("VERISHIFT_ZOSMF_ALLOWED_DATASETS", settings.zosmf_allowed_datasets))
               if not value]
    if missing:
        raise MainframeError(503, "mainframe_not_configured", "set " + ", ".join(missing))
    return Profile(zowe.adapter_url(), "", token, _allowlist(), "", provider="zowe")


def profile() -> Profile:
    if settings.mainframe_provider == "zowe":
        return _zowe_profile()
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
    _allowlist()
    ca_file = settings.zosmf_ca_file
    if ca_file:
        try:
            if not os.path.isfile(ca_file):
                raise OSError
            ssl.create_default_context(cafile=ca_file)
        except OSError:  # ssl.SSLError is one too
            raise MainframeError(503, "mainframe_not_configured",
                                 "VERISHIFT_ZOSMF_CA_FILE is not a readable PEM certificate file")
    return Profile(url, settings.zosmf_user, settings.zosmf_password.get_secret_value(), allowed, ca_file)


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


def _get(connection: Profile, path: str, limit: int, headers: dict | None = None,
         deadline: float | None = None) -> bytes:
    if deadline is None:
        deadline = time.monotonic() + IMPORT_SECONDS
    token = base64.b64encode(f"{connection.user}:{connection.password}".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(connection.url + path, method="GET", headers={
        "Authorization": f"Basic {token}", "X-CSRF-ZOSMF-HEADER": "true", **(headers or {})})
    try:
        with open_url(request, connection.ca_file) as response:
            body = read_limited(response, limit, deadline)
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
    except http.client.HTTPException:  # includes a connection closed before the whole body arrived
        raise MainframeError(502, "mainframe_error", "z/OSMF sent an incomplete or invalid response")
    if len(body) > limit:
        raise MainframeError(502, "mainframe_response_too_large", "the response exceeds the size limit")
    return body


def _items(connection: Profile, path: str, key: str, deadline: float | None = None,
           headers: dict | None = None, rows: list | None = None) -> tuple[list[str], bool]:
    """The names, and whether the list may be incomplete: a full page or z/OSMF saying there is more.
    With rows, the whole items are appended to it."""
    body = _get(connection, path, MAX_JSON_BYTES, {"X-IBM-Max-Items": str(MAX_LIST), **(headers or {})}, deadline)
    try:
        document = json.loads(body)
        names = [item[key] for item in document["items"]]
        if not all(isinstance(n, str) and n.isascii() for n in names):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise MainframeError(502, "mainframe_error", "z/OSMF returned an unexpected document")
    if rows is not None:
        rows.extend(document["items"])
    return names, len(names) >= MAX_LIST or document.get("moreRows") is True


def _attribute(value) -> str | None:
    """z/OSMF shows "?" for what it cannot tell."""
    return value if isinstance(value, str) and value.isascii() and value not in ("", "?") else None


def _metadata(name: str, row: dict) -> dict:
    dsorg, recfm, lrecl = (_attribute(row.get(k)) for k in ("dsorg", "recfm", "lrecl"))
    organization = ("unknown" if dsorg is None else "partitioned" if dsorg in ("PO", "PO-E")
                    else "sequential" if dsorg == "PS" else "unsupported")
    return {"name": name, "dsorg": dsorg, "recfm": recfm,
            "lrecl": int(lrecl) if lrecl and lrecl.isdigit() else None, "organization": organization}


def _listed(connection: Profile, pattern: str, deadline: float | None = None) -> tuple[list[tuple[str, dict]], bool]:
    """(name, attributes) for one dslevel filter."""
    if connection.provider == "zowe":
        from . import zowe
        return zowe.dataset_rows(connection, pattern, deadline)
    rows: list = []
    query = urllib.parse.urlencode({"dslevel": pattern})
    names, truncated = _items(connection, f"/zosmf/restfiles/ds?{query}", "dsname", deadline,
                              {"X-IBM-Attributes": "base"}, rows)
    return list(zip(names, rows)), truncated


def dataset_details(connection: Profile) -> tuple[list[dict], bool]:
    found: dict[str, dict] = {}
    truncated = False
    for pattern in connection.allowed:
        entries, more = _listed(connection, pattern)
        truncated |= more
        found.update((name, _metadata(name, row)) for name, row in entries if is_allowed(name, connection.allowed))
    return [found[name] for name in sorted(found)], truncated


def list_datasets(connection: Profile) -> tuple[list[str], bool]:
    details, truncated = dataset_details(connection)
    return [d["name"] for d in details], truncated


def _permitted(connection: Profile, dataset: str) -> str:
    name = dataset_name(dataset)
    if not is_allowed(name, connection.allowed):
        raise MainframeError(403, "dataset_not_allowed", "the dataset is not on the server allowlist")
    return name


def list_members(connection: Profile, dataset: str, deadline: float | None = None) -> tuple[list[str], bool]:
    name = _permitted(connection, dataset)
    if connection.provider == "zowe":
        from . import zowe
        return zowe.member_names(connection, name, deadline)
    return _items(connection, f"/zosmf/restfiles/ds/{urllib.parse.quote(name, safe='.')}/member", "member", deadline)


def _member_raw(connection: Profile, dataset: str, member: str, deadline: float) -> bytes:
    """Both names already validated and permitted."""
    if connection.provider == "zowe":
        from . import zowe
        return zowe.member_bytes(connection, dataset, member, MAX_FILE_BYTES, deadline)
    path = urllib.parse.quote(f"{dataset}({member})", safe=".()")
    return _get(connection, f"/zosmf/restfiles/ds/{path}", MAX_FILE_BYTES, {"X-IBM-Data-Type": "text"}, deadline)


def _member_text(body: bytes) -> str:
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode("latin-1")  # z/OSMF text conversion defaults to ISO8859-1


def describe(connection: Profile, dataset: str, deadline: float) -> dict:
    """The attributes of one allowlisted dataset."""
    name = _permitted(connection, dataset)
    entries, _ = _listed(connection, name, deadline)  # a full name as the filter
    for found, row in entries:
        if found == name:
            return _metadata(name, row)
    raise MainframeError(404, "mainframe_not_found", "not found, or not permitted for the configured user")


def _records(body: bytes) -> list[bytes]:
    """z/OSMF record mode: every record is preceded by its length, 4 bytes big-endian."""
    records, position = [], 0
    while position < len(body):
        end = position + 4 + int.from_bytes(body[position:position + 4], "big")
        if position + 4 > len(body) or end > len(body):
            raise MainframeError(502, "mainframe_error", "z/OSMF sent a malformed record stream")
        records.append(body[position + 4:end])
        position = end
    return records


def _content_bytes(connection: Profile, name: str, member: str | None, mode: str, encoding: str | None,
                   deadline: float) -> bytes:
    limit = MAX_FRAMED_BYTES if mode == "record" else MAX_FILE_BYTES
    if connection.provider == "zowe":
        from . import zowe
        return zowe.content_bytes(connection, name, member, mode, encoding, limit, deadline)
    path = urllib.parse.quote(f"{name}({member})" if member else name, safe=".()")
    headers = {"X-IBM-Data-Type": f"text;fileEncoding={encoding}" if mode == "text" and encoding else mode,
               "X-IBM-Migrated-Recall": "error"}  # reading must not recall anything
    if mode == "text":
        headers["Content-Type"] = "text/plain; charset=UTF-8"
    return _get(connection, f"/zosmf/restfiles/ds/{path}", limit, headers, deadline)


def read_content(connection: Profile, dataset: str, member: str | None, mode: str = "record",
                 encoding: str | None = None, deadline: float | None = None,
                 attributes: dict | None = None) -> tuple[dict, bytes, list[int] | None]:
    """(metadata, bytes, record lengths) of a sequential dataset or one member. Bytes are what z/OSMF sent:
    nothing is decoded, trimmed or padded."""
    if mode not in ("record", "binary", "text") or (encoding and not _ENCODING.fullmatch(encoding)):
        raise MainframeError(422, "invalid_request", "unknown mode or encoding")
    deadline = deadline or time.monotonic() + IMPORT_SECONDS
    name = _permitted(connection, dataset)
    member = member_name(member) if member is not None else None
    attributes = attributes or describe(connection, name, deadline)
    wanted = "partitioned" if member else "sequential"
    if attributes["organization"] != wanted:
        raise MainframeError(422, "unsupported_dataset_organization",
                             f"a {wanted} dataset is needed; this one is {attributes['organization']}")
    recfm = attributes["recfm"]
    if mode != "binary" and (recfm is None or recfm[0] not in "FV"):
        raise MainframeError(422, "unsupported_record_format",
                             "record and text modes need a fixed or variable record format; use binary")
    body = _content_bytes(connection, name, member, mode, encoding, deadline)
    lengths = None
    if mode == "record":
        records = _records(body)
        lengths, data = [len(r) for r in records], b"".join(records)
    else:
        data = body
    if len(data) > MAX_FILE_BYTES:
        raise MainframeError(502, "mainframe_response_too_large", "the response exceeds the size limit")
    metadata = {
        "dataset": name, "member": member, "dsorg": attributes["dsorg"], "recfm": recfm,
        "lrecl": attributes["lrecl"], "mode": mode, "byte_length": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "framed_sha256": hashlib.sha256(body).hexdigest() if mode == "record" else None,
        "source_encoding": encoding or ("IBM-1047" if mode == "text" else None),
        "encoding_provenance": "declared" if encoding else "assumed" if mode == "text" else "unknown",
        "lossless": mode != "text", "source": connection.origin,
    }
    return metadata, data, lengths


def as_text(content: str) -> str:
    if "\x00" in content:
        raise MainframeError(422, "not_text", "the content is not text")
    return content


def read_member(connection: Profile, dataset: str, member: str) -> tuple[str, str, str]:
    """(dataset, member, content) of one allowlisted member, decoded as an import would. Nothing is stored."""
    name, member = _permitted(connection, dataset), member_name(member)
    body = _member_raw(connection, name, member, time.monotonic() + IMPORT_SECONDS)
    return name, member, as_text(_member_text(body))


def fetch_sources(connection: Profile, sources: list[tuple[str, list[str] | None, str]],
                  resolve_copybooks: bool = False) -> list[dict]:
    """sources: (dataset, members or None for all, "program" | "copybook"). Returns validated records.
    With resolve_copybooks the copybook sources are libraries, searched in order for what is copied."""
    wanted = []
    deadline = time.monotonic() + IMPORT_SECONDS  # one limit for listing and retrieval together
    libraries = [s for s in sources if s[2] == "copybook"] if resolve_copybooks else []
    if libraries:
        sources = [s for s in sources if s[2] != "copybook"]
        if not sources:
            raise ImportRejected([{"path": None, "reason": "resolving copybooks needs a program source"}])
    for dataset, members, kind in sources:
        name = _permitted(connection, dataset)
        names = members
        if names is None:
            names, truncated = list_members(connection, name, deadline)
            if truncated:  # importing part of a dataset would look like all of it
                raise ImportRejected([{"path": None, "reason": "the member list was cut off; name the members needed"}])
        wanted.extend((name, member_name(m), ".cbl" if kind == "program" else ".cpy") for m in names)
        if len(wanted) > MAX_FILES:
            raise ImportRejected([{"path": None, "reason": f"more than {MAX_FILES} members; name the ones needed"}])
    files, total = [], 0

    def fetch(dataset: str, member: str, suffix: str) -> None:
        nonlocal total
        if time.monotonic() > deadline:
            raise MainframeError(504, "mainframe_timeout", "the import did not finish in time")
        body = _member_raw(connection, dataset, member, deadline)
        total += len(body)
        if total > MAX_TOTAL_BYTES:
            raise ImportRejected([{"path": None, "reason": f"import exceeds {MAX_TOTAL_BYTES} bytes in total"}])
        files.append((f"{dataset}/{member}{suffix}", _member_text(body)))

    for item in wanted:
        fetch(*item)
    if libraries:
        _fetch_copybooks(connection, libraries, files, fetch, deadline)
    return validate_files(files)


def _fetch_copybooks(connection: Profile, libraries: list, files: list, fetch, deadline: float) -> None:
    """Fetch what the files COPY, nested copies included. The first library holding a member wins,
    as with a SYSLIB concatenation."""
    listed: dict[str, list[str]] = {}

    def members_of(dataset: str, named: list[str] | None) -> list[str]:
        name = _permitted(connection, dataset)
        if named is not None:
            return [member_name(m) for m in named]
        if name not in listed:
            listed[name], truncated = list_members(connection, name, deadline)
            if truncated:  # a member could be missed, and a later library would then win wrongly
                raise ImportRejected([{"path": None, "reason": f"the member list of {name} was cut off"}])
        return listed[name]

    missing, position = set(), 0
    while position < len(files):  # grows while copybooks bring in more
        path, content = files[position]
        position += 1
        for name, _line, _problem in scan(content).copies:
            member = name.upper()
            if copy_candidates(name, [p for p, _ in files if p.endswith(".cpy")]) or not _MEMBER.fullmatch(member):
                continue  # present, or not a member name: the dependency report explains the latter
            found = next((d for d, named, _ in libraries if member in members_of(d, named)), None)
            if found is None:
                missing.add((member, path))
                continue
            fetch(_permitted(connection, found), member, ".cpy")
            if len(files) > MAX_FILES:
                raise ImportRejected([{"path": None, "reason": f"more than {MAX_FILES} members"}])
    if missing:
        raise ImportRejected([{"path": path, "reason": f"copybook {member} is in none of the libraries"}
                              for member, path in sorted(missing)])
