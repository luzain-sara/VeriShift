"""The read-only file manifest of a run: what was verified, on both sides, by name and hash.

Paths are snapshot paths or fixed names, never server paths."""
import hashlib

from . import bundle
from .projects.dependencies import COPYBOOK_SUFFIXES, scan

PASTED_COBOL = "program.cbl"  # a run created from pasted text has no file name of its own
SINGLE_PYTHON = "program.py"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _entry(path: str, language: str, role: str, digest: str) -> dict:
    return {"path": path, "language": language, "role": role, "sha256": digest}


def _cobol(conn, run: dict) -> list[dict]:
    if run.get("snapshot_id") is None:
        return [_entry(PASTED_COBOL, "cobol", "entry_point", _sha(run["cobol_source"]))]
    entry = run["module_path"]
    found = []
    # the stored source map names every file that contributed a line to cobol_source
    for path in dict.fromkeys([entry, *(s["path"] for s in run.get("source_map") or [])]):
        row = conn.execute("SELECT sha256, content FROM snapshot_files WHERE snapshot_id = ? AND path = ?",
                           (run["snapshot_id"], path)).fetchone()
        if row is None:
            continue
        program = not path.casefold().endswith(COPYBOOK_SUFFIXES) and scan(row["content"]).program_ids
        role = "entry_point" if path == entry else "program" if program else "copybook"
        found.append(_entry(path, "cobol", role, row["sha256"]))
    return found


def _python(source: str | None) -> list[dict]:
    if source is None:
        return []
    try:
        parsed = bundle.parse(source)
    except bundle.BundleError:
        parsed = None  # shown as the one text it is; it cannot run as a bundle
    if parsed is None:
        return [_entry(SINGLE_PYTHON, "python", "entry_point", _sha(source))]
    entry, modules = parsed
    return [_entry(path, "python", "entry_point" if path == entry else "module", _sha(text))
            for path, text in modules.items()]


def manifest(conn, run: dict) -> list[dict]:
    return _cobol(conn, run) + _python(run.get("python_source"))
