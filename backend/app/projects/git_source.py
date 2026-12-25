"""Import from a public GitHub repository through its HTTPS zip archive.

No git program runs, so no hooks, filters, submodules or protocol helpers can execute. The only
host contacted is codeload.github.com, the URL is built from validated parts, redirects are refused
and no credential is ever sent: a private repository looks like a missing one. Only COBOL sources
and copybooks are decompressed, into memory, and nothing is written to the server filesystem."""
import http.client
import io
import re
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

from .ingest import (ALLOWED_SUFFIXES, MAX_FILE_BYTES, MAX_FILES, MAX_TOTAL_BYTES, ImportRejected, _content_problem,
                     normalize_path, printable, validate_files)
from .net import read_limited

HOST = "https://codeload.github.com"
MAX_ARCHIVE_BYTES = 20_000_000
MAX_ENTRIES = 10_000
MAX_DIRECTORY_BYTES = 4_000_000  # the zip listing is held in memory, one object per entry
MAX_SKIPPED_LISTED = 200
SOCKET_SECONDS = 20
TOTAL_SECONDS = 60
_REPOSITORY = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")
_SHA = re.compile(r"[0-9a-f]{40}")


class GitImportError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # the 3xx then surfaces as an HTTPError


def open_url(url: str):
    """The only network call. Tests replace it."""
    request = urllib.request.Request(url, headers={"User-Agent": "veriShift-import"})
    return urllib.request.build_opener(_NoRedirect).open(request, timeout=SOCKET_SECONDS)


def parse_repository(url: str) -> tuple[str, str]:
    match = _REPOSITORY.fullmatch(url)
    if not match or match.group(2) in (".", ".."):
        raise GitImportError(422, "invalid_repository",
                             "only https://github.com/<owner>/<repository> is supported, without credentials")
    return match.group(1), match.group(2)


def check_ref(ref: str) -> str:
    if (not _REF.fullmatch(ref) or ".." in ref or "//" in ref or "/." in ref
            or ref.endswith(("/", ".", ".lock"))):
        raise GitImportError(422, "invalid_ref", "ref must be a branch, tag or commit SHA")
    return ref


def download(owner: str, repository: str, ref: str) -> bytes:
    url = f"{HOST}/{owner}/{repository}/zip/{urllib.parse.quote(ref, safe='/')}"
    too_large = GitImportError(413, "repository_too_large", f"the archive exceeds {MAX_ARCHIVE_BYTES} bytes")
    deadline = time.monotonic() + TOTAL_SECONDS
    try:
        with open_url(url) as response:
            body = read_limited(response, MAX_ARCHIVE_BYTES, deadline)
    except urllib.error.HTTPError as error:
        if error.code in (400, 401, 403, 404):
            raise GitImportError(404, "repository_not_found",
                                 "no public repository and ref found (private repositories are not supported)")
        raise GitImportError(502, "fetch_failed", f"GitHub answered with status {error.code}")
    except TimeoutError:
        raise GitImportError(504, "fetch_timeout", "the download did not finish in time")
    except (urllib.error.URLError, OSError, ValueError) as error:
        if isinstance(getattr(error, "reason", None), TimeoutError):
            raise GitImportError(504, "fetch_timeout", "the download did not finish in time")
        raise GitImportError(502, "fetch_failed", "GitHub could not be reached")
    except http.client.HTTPException:
        raise GitImportError(502, "fetch_failed", "GitHub sent an incomplete or invalid response")
    if len(body) > MAX_ARCHIVE_BYTES:
        raise too_large
    return body


def _directory_problem(data: bytes) -> bool:
    """True when the zip listing is too large to load. Checked before ZipFile reads it all, the same
    way ZipFile finds it. GitHub uses zip64 only far beyond the limits here."""
    end = data.rfind(b"PK\x05\x06", max(0, len(data) - 65_557))
    if end < 0:
        return False  # ZipFile rejects it
    if data[max(0, end - 20):end].startswith(b"PK\x06\x07"):
        return True
    return int.from_bytes(data[end + 12:end + 16], "little") > MAX_DIRECTORY_BYTES


def read_archive(data: bytes, ref: str, subdirectory: str = "") -> dict:
    """{commit_sha, records, skipped, skipped_count, notes}. Raises ImportRejected or GitImportError."""
    bad = GitImportError(502, "invalid_archive", "the downloaded archive is not usable")
    if _directory_problem(data):
        raise GitImportError(413, "repository_too_large", "the repository lists too many entries")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError):
        raise bad
    commit = archive.comment.decode("ascii", "replace")
    if not _SHA.fullmatch(commit):
        raise bad  # without a commit SHA the snapshot would have no provenance
    if _SHA.fullmatch(ref.lower()) and ref.lower() != commit:
        raise GitImportError(502, "commit_mismatch", "the archive is not of the requested commit")
    entries = archive.infolist()
    if len(entries) > MAX_ENTRIES:
        raise GitImportError(413, "repository_too_large", f"the repository has more than {MAX_ENTRIES} entries")

    prefix = ""
    if subdirectory.strip("/"):
        try:
            prefix = normalize_path(subdirectory.strip("/")) + "/"
        except ValueError as e:
            raise ImportRejected([{"path": printable(subdirectory), "reason": str(e)}])
    accepted, skipped, notes, total, skipped_count = [], [], [], 0, 0

    def skip(path: str, reason: str):
        nonlocal skipped_count
        skipped_count += 1
        if len(skipped) < MAX_SKIPPED_LISTED:
            skipped.append({"path": printable(path), "reason": reason})

    for entry in entries:
        _, _, path = entry.filename.partition("/")  # GitHub puts everything under one folder
        if not path or entry.is_dir() or not path.startswith(prefix):
            continue
        if path == ".gitmodules":
            notes.append("The repository declares submodules; their contents are not fetched.")
        if stat.S_ISLNK(entry.external_attr >> 16):
            skip(path, "symbolic link")
            continue
        if not path.casefold().endswith(ALLOWED_SUFFIXES):
            skip(path, "not a COBOL source or copybook")
            continue
        try:
            normalize_path(path)
        except ValueError as e:
            skip(path, str(e))
            continue
        try:
            with archive.open(entry) as handle:
                raw = handle.read(MAX_FILE_BYTES + 1)  # bounded whatever the header claims
        except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError, OSError, EOFError, ValueError):
            raise bad
        if len(raw) > MAX_FILE_BYTES:
            skip(path, f"file exceeds {MAX_FILE_BYTES} bytes")
            continue
        if raw.startswith(b"version https://git-lfs"):
            skip(path, "Git LFS pointer; the file content is not in the archive")
            continue
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            skip(path, "not UTF-8 text (EBCDIC or another encoding is not converted)")
            continue
        problem = _content_problem(content)
        if problem:
            skip(path, problem)
            continue
        total += len(raw)
        accepted.append((path, content))
        if len(accepted) > MAX_FILES or total > MAX_TOTAL_BYTES:
            raise ImportRejected([{"path": None, "reason": f"more than {MAX_FILES} COBOL files or "
                                   f"{MAX_TOTAL_BYTES} bytes; choose a subdirectory"}])
    if not accepted:
        raise ImportRejected([{"path": None, "reason": "no importable COBOL source or copybook was found"}]
                             + skipped[:20])
    return {"commit_sha": commit, "records": validate_files(accepted), "skipped": skipped,
            "skipped_count": skipped_count, "notes": notes}
