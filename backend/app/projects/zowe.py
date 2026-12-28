"""Client of the optional Zowe SDK adapter (zowe-adapter/), used when VERISHIFT_MAINFRAME_PROVIDER=zowe.

The adapter is started separately, listens on this machine only and holds the mainframe credentials;
this process knows only its service token. The allowlist and import limits stay in zosmf.py."""
import base64
import http.client
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from ..config import settings
from .net import read_limited
from .zosmf import MAX_JSON_BYTES, SOCKET_SECONDS, MainframeError

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# adapter code -> (status, code of this API, message)
_ERRORS = {
    "unauthorized": (503, "mainframe_not_configured", "the Zowe adapter rejected VERISHIFT_ZOWE_ADAPTER_TOKEN"),
    "missing_profile": (503, "mainframe_not_configured", "the Zowe adapter has no such connection profile"),
    "missing_credentials": (503, "mainframe_not_configured", "the Zowe adapter has no usable credentials"),
    "invalid_configuration": (503, "mainframe_not_configured", "the Zowe connection profile is invalid"),
    "auth_failed": (502, "mainframe_auth_failed", "z/OSMF rejected the configured credentials"),
    "tls_failed": (502, "mainframe_tls_failed", "the z/OSMF certificate was not accepted"),
    "timeout": (504, "mainframe_timeout", "z/OSMF did not answer in time"),
    "unreachable": (502, "mainframe_unreachable", "z/OSMF could not be reached"),
    "too_large": (502, "mainframe_response_too_large", "the response exceeds the size limit"),
    "path_not_allowed": (403, "path_not_allowed", "the path is outside the adapter's USS folder"),
    "jcl_not_allowed": (403, "jcl_not_allowed", "the JCL member is not on the adapter's allowlist"),
    "uss_not_configured": (503, "mainframe_not_configured", "set ZOWE_ADAPTER_USS_ROOT on the adapter"),
    "python_not_configured": (503, "mainframe_not_configured", "set ZOWE_ADAPTER_PYTHON on the adapter"),
    "path_too_long": (422, "uss_path_too_long", "the USS folder path is too long for one JCL record"),
    "folder_not_created": (409, "uss_folder_not_created", "the folder exists or its parent does not"),
    "integrity_failed": (502, "integrity_failed", "an uploaded file did not read back unchanged"),
}


def adapter_url() -> str:
    """The token goes only to this machine."""
    url = settings.zowe_adapter_url.rstrip("/")
    try:
        parts = urllib.parse.urlsplit(url)
        valid = (parts.scheme == "http" and parts.hostname in LOOPBACK and parts.port
                 and not (parts.username or parts.query or parts.fragment or parts.path))
    except ValueError:
        valid = False
    if not valid:
        raise MainframeError(503, "mainframe_not_configured",
                             "VERISHIFT_ZOWE_ADAPTER_URL must be http://127.0.0.1:<port>")
    return url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _call(connection, operation: str, body: dict, limit: int, deadline: float | None) -> dict:
    deadline = deadline or time.monotonic() + SOCKET_SECONDS * 2
    request = urllib.request.Request(f"{connection.url}/v1/{operation}", data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {connection.password}",
                                              "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    try:
        # The adapter waits up to its own timeout for z/OSMF; this wait is longer, so its answer arrives.
        with opener.open(request, timeout=max(1.0, min(125.0, deadline - time.monotonic()))) as response:
            raw = read_limited(response, limit, deadline)
    except urllib.error.HTTPError as error:
        try:
            code = json.loads(error.read(1000))["error"]
        except (OSError, ValueError, KeyError, TypeError):
            code = None
        raise _error(code if isinstance(code, str) else None, operation) from None
    except (TimeoutError, socket.timeout):
        raise MainframeError(504, "mainframe_timeout", "the Zowe adapter did not answer in time") from None
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as error:
        if isinstance(getattr(error, "reason", None), (TimeoutError, socket.timeout)):
            raise MainframeError(504, "mainframe_timeout", "the Zowe adapter did not answer in time") from None
        raise MainframeError(502, "mainframe_unreachable",
                             "the Zowe adapter is not reachable; is it running?") from None
    if len(raw) > limit:
        raise MainframeError(502, "mainframe_response_too_large", "the response exceeds the size limit")
    try:
        document = json.loads(raw)
        if operation != "capabilities":
            connection.upstream[:] = [str(document["host"])]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise _unexpected() from None
    return document


def _unexpected() -> MainframeError:
    return MainframeError(502, "mainframe_error", "the Zowe adapter returned an unexpected document")


def _error(code: str | None, operation: str) -> MainframeError:
    if code in _ERRORS:
        return MainframeError(*_ERRORS[code])
    listing = operation == "datasets"  # its routes document no 403 or 404
    if code in ("not_found", "forbidden") and not listing:
        return MainframeError(404, "mainframe_not_found", "not found, or not permitted for the configured user")
    if code == "forbidden":
        return MainframeError(502, "mainframe_error", "the configured user is not permitted to list datasets")
    if code == "not_allowed":
        if listing:
            return MainframeError(503, "mainframe_not_configured", "the adapter's dataset allowlist differs")
        return MainframeError(403, "dataset_not_allowed", "the dataset is not on the adapter's allowlist")
    return MainframeError(502, "mainframe_error", "the Zowe request failed")


def _names(values) -> list[str]:
    if not isinstance(values, list) or not all(isinstance(n, str) and n.isascii() for n in values):
        raise _unexpected()
    return values


def dataset_rows(connection, pattern: str, deadline: float | None = None) -> tuple[list[tuple[str, dict]], bool]:
    document = _call(connection, "datasets", {"pattern": pattern}, MAX_JSON_BYTES, deadline)
    try:
        items = list(document["items"])
        names = _names([item["dsname"] for item in items])
        return list(zip(names, items)), document["truncated"] is not False
    except (KeyError, TypeError):
        raise _unexpected() from None


def content_bytes(connection, dataset: str, member: str | None, mode: str, encoding: str | None, limit: int,
                  deadline: float) -> bytes:
    """As z/OSMF sent it: record mode keeps the length prefixes."""
    body = {"dataset": dataset, "mode": mode, "maxBytes": limit,
            **({"member": member} if member else {}), **({"encoding": encoding} if encoding else {})}
    document = _call(connection, "content", body, limit * 2 + 1000, deadline)
    try:
        content = base64.b64decode(document["content_base64"], validate=True)
    except (ValueError, KeyError, TypeError):
        raise _unexpected() from None
    if len(content) > limit:
        raise MainframeError(502, "mainframe_response_too_large", "the response exceeds the size limit")
    return content


def member_names(connection, dataset: str, deadline: float | None) -> tuple[list[str], bool]:
    document = _call(connection, "members", {"dataset": dataset}, MAX_JSON_BYTES, deadline)
    return _names(document.get("members")), document.get("truncated") is not False


def member_bytes(connection, dataset: str, member: str, limit: int, deadline: float) -> bytes:
    document = _call(connection, "member", {"dataset": dataset, "member": member, "maxBytes": limit},
                     limit * 2 + 1000, deadline)  # base64 and the envelope
    try:
        content = base64.b64decode(document["content_base64"], validate=True)
    except (ValueError, KeyError, TypeError):
        raise _unexpected() from None
    if len(content) > limit:
        raise MainframeError(502, "mainframe_response_too_large", "the response exceeds the size limit")
    return content


# ---------- USS and jobs (adapter: roundtrip.js) ----------

def _encoded(files: dict[str, bytes]) -> list[dict]:
    return [{"name": name, "content_base64": base64.b64encode(data).decode("ascii")} for name, data in files.items()]


def _operate(connection, operation: str, body: dict, limit: int = MAX_JSON_BYTES, seconds: float | None = None):
    return _call(connection, operation, body, limit, time.monotonic() + seconds if seconds else None)


def capabilities(connection) -> dict:
    document = _operate(connection, "capabilities", {})
    try:
        return {"deploy": bool(document["deploy"]), "run_python": bool(document["run_python"]),
                "environment": str(document["environment"]), "uss_root": document["uss_root"], "jcl_members": _names(document["jcl_members"])}
    except KeyError:
        raise _unexpected() from None


def uss_list(connection, path: str) -> tuple[list[dict], bool]:
    document = _operate(connection, "uss/list", {"path": path})
    try:
        entries = [{"name": str(e["name"]), "type": str(e["type"]), "size": int(e["size"])}
                   for e in document["entries"]]
        return entries, document["truncated"] is not False
    except (KeyError, TypeError, ValueError):
        raise _unexpected() from None


def uss_file(connection, path: str) -> bytes:
    document = _operate(connection, "uss/file", {"path": path}, MAX_JSON_BYTES)
    try:
        return base64.b64decode(document["content_base64"], validate=True)
    except (ValueError, KeyError, TypeError):
        raise _unexpected() from None


def uss_create(connection, folder: str, files: dict[str, bytes], seconds: float) -> tuple[str, list[dict]]:
    document = _operate(connection, "uss/create", {"folder": folder, "files": _encoded(files)}, seconds=seconds)
    try:
        stored = [{"name": str(f["name"]), "sha256": str(f["sha256"]), "size": int(f["size"]),
                   "intact": f["intact"] is True} for f in document["files"]]
        return str(document["directory"]), stored
    except (KeyError, TypeError, ValueError):
        raise _unexpected() from None


def _job(document: dict) -> tuple[str, str]:
    try:
        return str(document["jobname"]), str(document["jobid"])
    except KeyError:
        raise _unexpected() from None


def run_python(connection, folder: str, run: str, jobname: str, stdin: str, files: dict[str, str],
               seconds: float) -> tuple[str, str]:
    body = {"folder": folder, "run": run, "jobname": jobname,
            "stdin_base64": base64.b64encode(stdin.encode("utf-8")).decode("ascii"),
            "files": _encoded({name: text.encode("utf-8") for name, text in files.items()})}
    return _job(_operate(connection, "jobs/run-python", body, seconds=seconds))


def submit_member(connection, member: str) -> tuple[str, str]:
    return _job(_operate(connection, "jobs/submit-member", {"member": member}))


def job_status(connection, jobname: str, jobid: str) -> tuple[str, str | None]:
    document = _operate(connection, "jobs/status", {"jobname": jobname, "jobid": jobid})
    try:
        return str(document["status"]), document["retcode"]
    except KeyError:
        raise _unexpected() from None


def job_spool(connection, jobname: str, jobid: str) -> list[dict]:
    document = _operate(connection, "jobs/spool", {"jobname": jobname, "jobid": jobid}, 13_000_000, 120)
    try:
        return [{"stepname": str(f["stepname"]), "ddname": str(f["ddname"]), "content": str(f["content"]),
                 "truncated": f["truncated"] is True} for f in document["spool"]]
    except (KeyError, TypeError):
        raise _unexpected() from None
