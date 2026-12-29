"""Validation of an uploaded source set. Pure functions: nothing is read from or written to the
server filesystem, and no imported content is ever executed.

Clients upload relative paths and text; server paths are not accepted. git_source.py feeds the
same checks from a GitHub archive."""
import hashlib
import json
import re
import unicodedata

MAX_FILES = 200
MAX_FILE_BYTES = 500_000       # the same order as the run source limit
MAX_TOTAL_BYTES = 2_000_000
MAX_PATH = 240
MAX_DEPTH = 10
PROGRAM_SUFFIXES = (".cbl", ".cob", ".cobol")
COPYBOOK_SUFFIXES = (".cpy", ".copy")
JCL_SUFFIXES = (".jcl",)
ALLOWED_SUFFIXES = PROGRAM_SUFFIXES + COPYBOOK_SUFFIXES + JCL_SUFFIXES
WORKFLOW_MANIFEST = "manifest.json"  # written by Connect
DECLARED_SCENARIOS = "scenarios.json"  # at the root: the inputs a workflow acceptance must cover
DATASET_SUFFIXES = (".txt", ".dat")    # input data, only inside a folder named "data"


def allowed(path: str) -> bool:
    key = path.casefold()
    parts = key.split("/")
    return (key.endswith(ALLOWED_SUFFIXES) or parts[-1] == WORKFLOW_MANIFEST or key == DECLARED_SCENARIOS
            or (key.endswith(DATASET_SUFFIXES) and "data" in parts[:-1]))
_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$", re.IGNORECASE)
_FORBIDDEN_IN_SEGMENT = re.compile(r'[<>:"|?*\x00-\x1f\x7f]')
_CONTROL_IN_CONTENT = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")


class ImportRejected(ValueError):
    def __init__(self, issues: list[dict]):
        self.issues = issues
        super().__init__(f"{len(issues)} file(s) rejected")


def printable(text: str) -> str:
    """Safe to echo in a JSON error: no lone surrogates, bounded length."""
    return text.encode("utf-8", "replace").decode("utf-8")[:MAX_PATH]


def normalize_path(raw: str) -> str:
    """A relative POSIX path, or ValueError with the reason."""
    if not raw or len(raw) > MAX_PATH:
        raise ValueError(f"path must be 1..{MAX_PATH} characters")
    try:
        raw.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("path is not valid Unicode") from None
    path = unicodedata.normalize("NFC", raw).replace("\\", "/")
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        raise ValueError("absolute paths are not allowed")
    parts = [p for p in path.split("/") if p != "."]
    if not parts or len(parts) > MAX_DEPTH:
        raise ValueError(f"path must have 1..{MAX_DEPTH} segments")
    for part in parts:
        if part == "..":
            raise ValueError("parent directory references are not allowed")
        if not part or part != part.strip() or part.endswith("."):
            raise ValueError("empty, padded or dot-terminated path segment")
        if _FORBIDDEN_IN_SEGMENT.search(part) or _RESERVED.match(part):
            raise ValueError("path segment uses a reserved name or character")
    return "/".join(parts)


def _content_problem(content: str) -> str | None:
    try:
        size = len(content.encode("utf-8"))
    except UnicodeEncodeError:
        return "content is not valid UTF-8 text"
    if not content.strip():
        return "file is empty"
    if size > MAX_FILE_BYTES:
        return f"file exceeds {MAX_FILE_BYTES} bytes"
    if _CONTROL_IN_CONTENT.search(content):
        return "binary or control characters are not allowed"
    return None


def validate_files(files: list[tuple[str, str]]) -> list[dict]:
    """All-or-nothing. Returns records sorted by path; content is kept exactly as uploaded."""
    if not files or len(files) > MAX_FILES:
        raise ImportRejected([{"path": None, "reason": f"an import needs 1..{MAX_FILES} files"}])
    issues, records, seen, total = [], [], {}, 0
    for raw, content in files:
        try:
            path = normalize_path(raw)
        except ValueError as e:
            issues.append({"path": printable(raw), "reason": str(e)})
            continue
        key = path.casefold()
        if key in seen:
            issues.append({"path": path, "reason": f"duplicate of {seen[key]} after normalization"})
            continue
        seen[key] = path
        if not allowed(key):
            issues.append({"path": path, "reason": "unsupported file type; allowed: " + ", ".join(ALLOWED_SUFFIXES)})
            continue
        problem = _content_problem(content)
        if problem:
            issues.append({"path": path, "reason": problem})
            continue
        data = content.encode("utf-8")
        total += len(data)
        records.append({"path": path, "sha256": hashlib.sha256(data).hexdigest(),
                        "size_bytes": len(data), "content": content})
    for key, path in seen.items():
        parts = key.split("/")
        if any("/".join(parts[:i]) in seen for i in range(1, len(parts))):
            issues.append({"path": path, "reason": "a file and a folder share the same name"})
    if total > MAX_TOTAL_BYTES:
        issues.append({"path": None, "reason": f"import exceeds {MAX_TOTAL_BYTES} bytes in total"})
    if issues:
        raise ImportRejected(issues)
    return sorted(records, key=lambda r: r["path"])


def snapshot_digest(records: list[dict]) -> str:
    listing = [[r["path"], r["sha256"]] for r in records]
    return hashlib.sha256(json.dumps(listing, separators=(",", ":")).encode("utf-8")).hexdigest()
