"""A Python candidate made of several local modules, carried in the single `python_source` text.

    # verishift: python-bundle entry=main.py
    # verishift: file=main.py
    ...
    # verishift: file=billing/tax.py
    ...

Being one text, every module and the entry point are covered by the candidate's hash, seal and
approval. A source without the first line is an ordinary single-file program."""
from __future__ import annotations

import re
import sys

HEADER = "# verishift: python-bundle"
MAX_FILES = 50
_HEADER = re.compile(r"# verishift: python-bundle entry=(\S+)")
_FILE = re.compile(r"# verishift: file=(.*)")
_PART = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Windows opens a device for these, whatever the extension (the sandbox refuses them as file names too).
_DEVICE = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9])", re.IGNORECASE)
MAX_PATH = 120  # leaves room for the temporary folder within the Windows path limit
_FUTURE = re.compile(r"^from\s+__future__\s+import\b", re.MULTILINE)


class BundleError(ValueError):
    pass


def is_device_name(name: str) -> bool:
    return bool(_DEVICE.fullmatch(name))


def _check_path(path: str) -> None:
    parts = path.split("/")
    names = [*parts[:-1], parts[-1][:-3]]
    if (not path.endswith(".py") or len(path) > MAX_PATH
            or not all(_PART.fullmatch(p) and not _DEVICE.fullmatch(p) for p in names)):
        raise BundleError(f"unsafe module path {path!r}: use relative identifier names ending in .py")
    top = parts[0] if len(parts) > 1 else parts[0][:-3]
    if top in sys.stdlib_module_names:
        raise BundleError(f"module {path!r} would shadow the standard library module {top!r}")


def parse(source: str) -> tuple[str, dict[str, str]] | None:
    """(entry path, {path: text}), or None for a single-file source."""
    if not source.startswith(HEADER):
        return None
    lines = source.replace("\r\n", "\n").split("\n")
    header = _HEADER.fullmatch(lines[0].rstrip())
    if not header:
        raise BundleError("the first line must be: # verishift: python-bundle entry=<path>")
    files: dict[str, list[str]] = {}
    folders: dict[str, str] = {}
    current = None
    for line in lines[1:]:
        marker = _FILE.fullmatch(line.rstrip())
        if marker:
            path = marker.group(1)
            _check_path(path)
            # as module names: "a.py", "A.py" and the package "a/" all collide
            name = path[:-3].casefold()
            for other in (p[:-3].casefold() for p in files):
                if name == other or name.startswith(other + "/") or other.startswith(name + "/"):
                    raise BundleError(f"module {path!r} collides with another module")
            folder = ""
            for part in path.split("/")[:-1]:  # one folder on Windows, two on Linux
                folder += part + "/"
                if folders.setdefault(folder.casefold(), folder) != folder:
                    raise BundleError(f"folders of {path!r} differ only in letter case from another module's")
            if len(files) >= MAX_FILES:
                raise BundleError(f"more than {MAX_FILES} modules")
            current = files[path] = []
        elif current is not None:
            current.append(line)
        elif line.strip():
            raise BundleError("code before the first file marker")
    entry = header.group(1)
    if entry not in files:
        raise BundleError(f"entry module {entry!r} is not in the bundle")
    texts = {path: "\n".join(body).rstrip("\n") + "\n" for path, body in files.items()}
    # The whole bundle is also analyzed as one module (rules, mutants), where this must come first.
    if any(_FUTURE.search(text) for text in list(texts.values())[1:]):
        raise BundleError("'from __future__' is only supported in the first module of a bundle")
    return entry, texts


def layout(source: str):
    """Which modules make up a candidate; a repair must not change it."""
    try:
        parsed = parse(source)
    except BundleError as error:
        return "invalid", str(error)
    return None if parsed is None else (parsed[0], tuple(parsed[1]))


_LAUNCHER = """import runpy
import sys

ROOT, ENTRY, MODULES = {root!r}, {entry!r}, {paths!r}
for name in MODULES:
    try:
        with open(ROOT + "/" + name, encoding="utf-8") as handle:
            compile(handle.read(), name, "exec")
    except (SyntaxError, ValueError) as error:
        sys.stderr.write('File "/src/program.py", line 1\\n  in bundle module %s: %s\\n'
                         'SyntaxError: a bundle module does not parse\\n' % (name, error))
        sys.exit(1)
sys.path.insert(0, ROOT)
runpy.run_path(ROOT + "/" + ENTRY, run_name="__main__")
"""


def launcher(entry: str, paths: list[str], root: str) -> str:
    """The program the sandbox runs for a bundle. Every module is compiled first, and a module that
    does not parse is reported like an unparsed single file: none of the candidate's code ran."""
    return _LAUNCHER.format(root=root, entry=entry, paths=list(paths))


def rejected(reason: str) -> str:
    """The program the sandbox runs for a bundle that is not well formed."""
    message = f'File "/src/program.py", line 1\nSyntaxError: invalid python bundle: {reason}\n'
    return f"import sys\nsys.stderr.write({message!r})\nsys.exit(1)\n"
