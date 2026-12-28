"""Conservative COBOL dependency scan and copybook expansion.

This is NOT a COBOL parser. It recognizes comments, literals, PROGRAM-ID, COPY, CALL, EXEC and
REPLACE well enough to resolve a small supported subset, and reports everything else instead of
guessing. Nothing is executed.

Supported for modernization: `COPY name.` or `COPY "name.ext".` alone on its line, resolved to
exactly one file in the snapshot (nested copies allowed), and CALLs to programs contained in the
same source file. The sandbox compiles a single source file, so other CALLs block."""
from dataclasses import dataclass, field
from typing import NamedTuple
import re

from .ingest import COPYBOOK_SUFFIXES, PROGRAM_SUFFIXES

MAX_DEPTH = 10
MAX_PROGRAMS = 20
MAX_RESOLVED_CHARS = 500_000
MAX_EXPANSIONS = 500  # copybooks that only COPY each other emit no text, so count them too
MAX_VISITED_LINES = 100_000  # COPY lines emit no text either, so repeated visits are bounded as well
# What one response lists. Sources chosen to be adversarial otherwise produce hundreds of megabytes.
MAX_CANDIDATES = 10
MAX_ISSUES = 500
MAX_EDGES = 5_000
LOAN_PROMPT = "ENTER RECORD: ID|BALANCE|RATE|DAYS"
_TOKEN = re.compile(r"""("(?:[^"]|"")*"?|'(?:[^']|'')*'?)|(\*>.*)|(\.(?=\s|$))|((?:(?!\.(?:\s|$))[^\s"',;])+)""")
_DIRECTIVE = re.compile(r">>\s*SOURCE\s+(?:FORMAT\s+)?(?:IS\s+)?(FREE|FIXED)", re.IGNORECASE)


@dataclass(frozen=True)
class Token:
    kind: str   # "word" | "literal" | "period"
    text: str
    line: int


@dataclass
class Scan:
    source_format: str                 # "free" | "fixed"
    declared_format: str | None
    program_ids: list = field(default_factory=list)   # [(NAME, line)]
    copies: list = field(default_factory=list)        # [(name, line, problem | None)]
    calls: list = field(default_factory=list)         # [(target, line, "literal" | "dynamic")]
    unsupported: list = field(default_factory=list)   # [(construct, line, blocking)]
    has_procedure: bool = False
    has_loan_prompt: bool = False
    names: list = field(default_factory=list)         # PROGRAM-IDs as written; CALL is case sensitive
    ends: list = field(default_factory=list)          # names closed by END PROGRAM
    unlinkable: list = field(default_factory=list)    # [(word, line)] ENTRY / CANCEL


def detect_format(content: str) -> tuple[str, str | None]:
    declared = _DIRECTIVE.search(content)
    if declared:
        return declared.group(1).lower(), declared.group(1).lower()
    for line in content.splitlines():
        head = line[:6]
        if len(line) > 6 and line[6] == "*" and line[7:8] != ">" and (not head.strip() or head.isdigit()):
            return "fixed", None
        if len(head) == 6 and head.isdigit():
            return "fixed", None
    return "free", None


def _code(line: str, source_format: str) -> str:
    """The part of a line that can hold code."""
    if source_format == "fixed":
        if len(line) <= 6 or line[6] in "*/Dd":
            return ""
        return line[7:72]
    stripped = line.lstrip("\ufeff \t")
    return "" if stripped.startswith("*") else stripped


def _tokens(lines: list[str], source_format: str):
    for number, line in enumerate(lines, 1):
        for literal, comment, period, word in _TOKEN.findall(_code(line, source_format)):
            if literal:
                yield Token("literal", literal[1:-1] if len(literal) > 1 else "", number)
            elif period:
                yield Token("period", ".", number)
            elif word:
                yield Token("word", word, number)
            elif comment:
                break


def scan(content: str, default_format: str | None = None) -> Scan:
    source_format, declared = detect_format(content)
    if declared is None and default_format:
        source_format = default_format
    lines = content.splitlines()
    result = Scan(source_format, declared)
    tokens = list(_tokens(lines, source_format))
    per_line: dict[int, int] = {}
    for t in tokens:
        per_line[t.line] = per_line.get(t.line, 0) + 1

    def at(i):
        return tokens[i] if i < len(tokens) else None

    for i, token in enumerate(tokens):
        if token.kind == "literal":
            result.has_loan_prompt |= token.text == LOAN_PROMPT
            continue
        if token.kind != "word":
            continue
        word, following = token.text.upper(), at(i + 1)
        if word == "PROGRAM-ID":
            j = i + 1
            while at(j) and at(j).kind == "period":
                j += 1
            if at(j):
                result.program_ids.append((at(j).text.upper(), token.line))
                result.names.append(at(j).text)
        elif word == "END" and following and following.text.upper() == "PROGRAM" and at(i + 2):
            result.ends.append((at(i + 2).text.upper(), token.line))
        elif word in ("ENTRY", "CANCEL"):
            result.unlinkable.append((word, token.line))
        elif word == "PROCEDURE" and following and following.text.upper() == "DIVISION":
            result.has_procedure = True
        elif word == "COPY":
            end = at(i + 2)
            if following is None or following.kind == "period":
                result.copies.append(("", token.line, "COPY has no name"))
                continue
            problem = None
            if end is None or end.kind != "period":
                problem = "COPY with OF/IN/REPLACING/SUPPRESS or no terminating period is unsupported"
            elif not (following.line == end.line == token.line and per_line[token.line] == 3):
                problem = "COPY must be alone on its own line"
            result.copies.append((following.text, token.line, problem))
        elif word == "CALL":
            if following is None:
                continue
            kind = "literal" if following.kind == "literal" else "dynamic"
            result.calls.append((following.text, token.line, kind))
        elif word == "EXEC" and following:
            result.unsupported.append((f"EXEC {following.text.upper()}", token.line, True))
        elif word == "REPLACE":
            result.unsupported.append(("REPLACE text substitution", token.line, True))
        elif word in ("SELECT", "FD") and (word == "FD" or (at(i + 2) and at(i + 2).text.upper() == "ASSIGN")):
            result.unsupported.append(("file I/O (outside the stdin/stdout protocol)", token.line, False))
    for number, line in enumerate(lines, 1):
        code = _code(line, source_format).strip()
        if code.startswith(">>") and not _DIRECTIVE.match(code):
            result.unsupported.append(("compiler directive " + code.split()[0], number, True))
    return result


class LinkedProgram(NamedTuple):
    name: str               # PROGRAM-ID, upper case
    start: int              # first and last line of the program in the linked text
    end: int
    calls: tuple[str, ...]  # other programs of the text that it CALLs


def linked_programs(source: str) -> list[LinkedProgram] | None:
    """The programs of a text holding several of them one after another, the first being the entry, as
    resolve_module writes it. None for anything else: one program, nested or unclosed programs, or a
    CALL that does not name another program of the text."""
    result = scan(source)
    ids, ends = result.program_ids, result.ends
    names = [name for name, _ in ids]
    if len(ids) < 2 or len(set(names)) != len(ids) or [name for name, _ in ends] != names:
        return None
    if any(not begin < end for (_, begin), (_, end) in zip(ids, ends)) or any(
            not end < begin for (_, end), (_, begin) in zip(ends, ids[1:])):
        return None
    written = set(result.names)
    if any(kind != "literal" or target not in written for target, _, kind in result.calls):
        return None
    programs, first = [], 1
    for name, (_, last) in zip(names, ends):
        called = [target.upper() for target, line, _ in result.calls if first <= line <= last]
        programs.append(LinkedProgram(name, first, last, tuple(dict.fromkeys(c for c in called if c != name))))
        first = last + 1
    return programs


def _stem(path: str) -> str:
    return path.rsplit("/", 1)[-1].rsplit(".", 1)[0].casefold()


def copy_candidates(name: str, paths: list[str]) -> list[str]:
    """Every snapshot file a COPY name could mean. More than one is ambiguous: never pick."""
    wanted = name.replace("\\", "/").casefold()
    if "." in wanted or "/" in wanted:
        return sorted(p for p in paths if p.casefold() == wanted or p.casefold().endswith("/" + wanted))
    suffixes = COPYBOOK_SUFFIXES + PROGRAM_SUFFIXES
    return sorted(p for p in paths if _stem(p) == wanted and p.casefold().endswith(suffixes))


def _issue(code, path, line, name, message, blocking=True) -> dict:
    return {"code": code, "path": path, "line": line, "name": name, "message": message, "blocking": blocking}


def _named(found: list[str]) -> str:
    more = len(found) - MAX_CANDIDATES
    return ", ".join(found[:MAX_CANDIDATES]) + (f" and {more} more" if more > 0 else "")


def explain(supported: bool, issues: list[dict]) -> str:
    """One sentence on whether a module can be modernized, naming the first reasons."""
    shown = [i for i in issues if i["blocking"] != supported]
    reasons = "; ".join(f"{i['path']}:{i['line']} {i['message']}" for i in shown[:3])
    more = f" (and {len(shown) - 3} more)" if len(shown) > 3 else ""
    if supported:
        return "Can be modernized." if not shown else f"Can be modernized, with limits: {reasons}{more}."
    return f"Cannot be modernized: {reasons}{more}."


def cap_issues(issues: list[dict]) -> list[dict]:
    """At most MAX_ISSUES entries, blocking ones first, plus one that says how many are left out."""
    if len(issues) <= MAX_ISSUES:
        return issues
    kept = sorted(issues, key=lambda i: not i["blocking"])[:MAX_ISSUES]
    return [*kept, _issue("issues_truncated", kept[0]["path"], 1, "", f"{len(issues) - MAX_ISSUES} more issues "
                          "are not listed", blocking=False)]


def inventory(files: dict[str, str]) -> dict:
    """Programs, copybooks, dependency edges and unresolved references of one snapshot."""
    # JCL and the workflow manifest are not COBOL and are not scanned
    paths = sorted(p for p in files if p.casefold().endswith(COPYBOOK_SUFFIXES + PROGRAM_SUFFIXES))
    scans = {p: scan(files[p]) for p in paths}
    programs: dict[str, list[str]] = {}
    for path, result in scans.items():
        for name, _ in result.program_ids:
            programs.setdefault(name, []).append(path)
    edges, issues, called = [], [], set()
    candidates: dict[str, list] = {}
    targets: dict[str, list] = {}
    for path, result in scans.items():
        for name, line, problem in result.copies:
            if name not in candidates:
                candidates[name] = copy_candidates(name, paths) if name else []
            found = candidates[name]
            status = ("unsupported" if problem else "missing" if not found
                      else "ambiguous" if len(found) > 1 else "resolved")
            edges.append({"kind": "copy", "from": path, "line": line, "name": name, "status": status,
                          "to": found[:MAX_CANDIDATES]})
            if status != "resolved":
                message = problem or (f"COPY {name}: no file in the snapshot" if not found
                                      else f"COPY {name}: matches " + _named(found))
                issues.append(_issue(f"{status}_copybook", path, line, name, message))
        own = {name for name, _ in result.program_ids}
        for target, line, kind in result.calls:
            upper = target.upper()
            if kind == "dynamic":
                found, status, message = [], "dynamic", f"CALL {target}: target is only known at run time"
            elif upper in own:
                found, status, message = [path], "internal", ""
            else:
                if upper not in targets:
                    targets[upper] = sorted(set(programs.get(upper, [])))
                    called.update(targets[upper])
                found = targets[upper]
                status = "missing" if not found else "ambiguous" if len(found) > 1 else "resolved"
                message = (f"CALL {target}: no program in the snapshot" if not found
                           else f"CALL {target}: matches " + _named(found) if len(found) > 1 else "")
                if status == "resolved" and target not in scans[found[0]].names:
                    message = f"CALL {target}: the PROGRAM-ID differs in letter case, and CALL is case sensitive"
            edges.append({"kind": "call", "from": path, "line": line, "name": target, "status": status,
                          "to": found[:MAX_CANDIDATES]})
            if message:
                code = "call_case_mismatch" if status == "resolved" else f"{status}_call"
                issues.append(_issue(code, path, line, target, message))
        for construct, line, blocking in result.unsupported:
            issues.append(_issue("unsupported_construct", path, line, construct,
                                 f"{construct} is not supported", blocking))
    listed = []
    for path in paths:
        result = scans[path]
        is_program = bool(result.program_ids) and not path.casefold().endswith(COPYBOOK_SUFFIXES)
        listed.append({"path": path, "kind": "program" if is_program else "copybook",
                       "source_format": result.source_format,
                       "program_ids": [name for name, _ in result.program_ids],
                       "entry_point": is_program and result.has_procedure and path not in called})
    return {"files": listed, "edges": edges, "issues": issues}


def _segments(line_refs: list[tuple[str, int]]) -> list[dict]:
    """Compress per-line origins into contiguous ranges."""
    segments: list[dict] = []
    for number, ref in enumerate(line_refs, 1):
        if ref is None:  # a line the linker added; it comes from no file
            continue
        path, original = ref
        last = segments[-1] if segments else None
        if last and last["path"] == path and last["end"] == number - 1 and last["path_end"] == original - 1:
            last["end"], last["path_end"] = number, original
        else:
            segments.append({"start": number, "end": number, "path": path,
                             "path_start": original, "path_end": original})
    return segments


def resolve_module(files: dict[str, str], module_path: str, cache: dict | None = None) -> dict:
    """Expand one entry program, and after it every program it CALLs by literal name. Returns {source, source_map, used_files, issues, blocking_codes, supported,
    visited_lines};
    `source` is None when anything blocking was found, so partial context is never presented as the
    whole program. `cache` may be shared between modules of the same files."""
    if module_path not in files:
        raise KeyError(module_path)
    cache = {} if cache is None else cache

    def scanned(path: str, default_format: str | None = None) -> Scan:
        if (path, default_format) not in cache:
            cache[path, default_format] = scan(files[path], default_format)
        return cache[path, default_format]

    def remembered(key: tuple, build):
        if key not in cache:
            cache[key] = build()
        return cache[key]

    main = scanned(module_path)
    found_issues: dict[tuple, dict] = {}  # deduplicated as they are found, not at the end
    recorded: set[str] = set()            # files whose own findings are already listed

    def add(issue: dict) -> None:
        found_issues.setdefault((issue["code"], issue["path"], issue["line"], issue["name"]), issue)

    refs: list[tuple[str, int]] = []
    out: list[str] = []
    used: list[str] = []
    paths = sorted(files)
    size = expansions = visited = 0
    scans = {module_path: main}

    if not main.program_ids or module_path.casefold().endswith(COPYBOOK_SUFFIXES):
        add(_issue("not_a_program", module_path, 1, module_path, "no PROGRAM-ID; not a program module"))

    def record_own_findings(path: str, result: Scan, lines: list[str]) -> None:
        if path != module_path:
            if result.declared_format and result.declared_format != main.source_format:
                add(_issue("format_mismatch", path, 1, path,
                           f"{result.declared_format}-format copybook in a {main.source_format}-format program"))
            elif main.source_format == "free":
                for n, line in enumerate(lines, 1):
                    s = line.lstrip("\ufeff \t")
                    if s.startswith("*") and not s.startswith("*>") or (line[:6].isdigit() and len(line) > 6):
                        add(_issue("format_mismatch", path, n, path, "fixed-format line in a free-format expansion"))
                        break
        for construct, line, blocking in result.unsupported:
            add(_issue("unsupported_construct", path, line, construct, f"{construct} is not supported", blocking))
        for target, line, kind in result.calls:
            if kind == "dynamic":
                add(_issue("dynamic_call", path, line, target, f"CALL {target}: target is only known at run time"))

    def expand(path: str, stack: tuple[str, ...]):
        nonlocal size, expansions, visited
        expansions += 1
        if path not in scans:
            scans[path] = scanned(path, main.source_format)
        result = scans[path]
        unit_calls.extend((path, target, line) for target, line, kind in result.calls if kind == "literal")
        unit_unlinkable.extend((path, word, line) for word, line in result.unlinkable)
        lines = remembered(("\0lines", path), files[path].splitlines)
        if path != module_path:
            used.append(path)
        if path not in recorded:
            recorded.add(path)
            record_own_findings(path, result, lines)
        copies = remembered(("\0copies", path, main.source_format),
                            lambda: {line: (name, problem) for name, line, problem in result.copies})
        for number, line in enumerate(lines, 1):
            visited += 1
            if visited > MAX_VISITED_LINES:
                return
            if number in copies:
                name, problem = copies[number]
                found = (remembered(("\0candidates", name), lambda: copy_candidates(name, paths))
                         if name and not problem else [])
                if problem:
                    add(_issue("unsupported_copybook", path, number, name, problem))
                elif not found:
                    add(_issue("missing_copybook", path, number, name, f"COPY {name}: no file in the snapshot"))
                elif len(found) > 1:
                    add(_issue("ambiguous_copybook", path, number, name, f"COPY {name}: matches " + _named(found)))
                elif found[0] in stack:
                    add(_issue("copy_cycle", path, number, name,
                               "COPY cycle: " + " -> ".join((*stack, found[0]))))
                elif len(stack) >= MAX_DEPTH:
                    add(_issue("copy_depth", path, number, name, f"COPY nesting exceeds {MAX_DEPTH}"))
                elif size <= MAX_RESOLVED_CHARS and expansions <= MAX_EXPANSIONS:
                    expand(found[0], (*stack, found[0]))
                continue
            text = line if path == module_path else line.lstrip("\ufeff")
            size += len(text) + 1
            if size > MAX_RESOLVED_CHARS:
                return
            out.append(text)
            refs.append((path, number))

    def programs_by_name() -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for path in paths:
            if not path.casefold().endswith(COPYBOOK_SUFFIXES):
                for name, _ in scanned(path).program_ids:
                    found.setdefault(name, []).append(path)
        return found

    def check_format(path: str) -> None:
        own = scanned(path)
        if own.declared_format:
            same = own.declared_format == main.source_format
        elif main.source_format == "free":
            same = own.source_format == "free"
        else:  # no fixed-format marks: it must still read as a program in fixed format
            same = own.source_format == "fixed" or bool(scanned(path, "fixed").program_ids)
        if not same:
            add(_issue("format_mismatch", path, 1, path, "called program's source format differs from the entry's"))

    def unit(path: str) -> dict[str, tuple[str, int]]:
        """Expand one program; returns the programs it calls, {path: where the CALL is}."""
        unit_calls.clear()
        unit_unlinkable.clear()
        start = len(out)
        expand(path, (path,))
        own = scans[path]
        inside = {name for name, _ in own.program_ids}
        targets: dict[str, tuple[str, int]] = {}
        for caller, target, line in unit_calls:
            if target.upper() in inside:
                continue
            found = remembered(("\0programs",), programs_by_name).get(target.upper(), [])
            if target.upper() == "SYSTEM" or target.upper().startswith(("CBL_", "C$")):
                add(_issue("external_call", caller, line, target, f"CALL {target}: system routines are not linked"))
            elif len(found) != 1:
                add(_issue("external_call", caller, line, target,
                           f"CALL {target}: " + (f"matches {_named(found)}" if found else "no program in the snapshot")))
            elif target not in scanned(found[0]).names:
                add(_issue("call_case_mismatch", caller, line, target,
                           f"CALL {target}: the PROGRAM-ID differs in letter case, and CALL is case sensitive"))
            else:
                targets.setdefault(found[0], (caller, line))
        if path != module_path or targets:
            if len(own.program_ids) != 1:
                add(_issue("unsupported_call", path, 1, path, "a linked file must hold exactly one program"))
            elif own.program_ids[0][0] not in [name for name, _ in own.ends] and len(out) > start:
                out.append(f"       END PROGRAM {own.names[0]}.")
                refs.append(None)
            for caller, word, line in unit_unlinkable:
                add(_issue("unsupported_call", caller, line, word, f"{word} is not supported in linked programs"))
        return targets

    unit_calls: list[tuple[str, str, int]] = []
    unit_unlinkable: list[tuple[str, str, int]] = []
    graph: dict[str, dict] = {}
    pending = [module_path]
    for path in pending:  # grows while it is walked: breadth first, in CALL order, each program once
        if path != module_path:
            check_format(path)
        graph[path] = unit(path)
        pending.extend(target for target in graph[path] if target not in pending)
        if len(pending) > MAX_PROGRAMS:
            add(_issue("unsupported_call", module_path, 1, module_path, f"more than {MAX_PROGRAMS} linked programs"))
            break
    finished: set[str] = set()

    def cycles(path: str, stack: tuple[str, ...]) -> None:
        for target, (caller, line) in graph.get(path, {}).items():
            if target in stack:
                add(_issue("call_cycle", caller, line, target,
                           "CALL cycle: " + " -> ".join((*stack[stack.index(target):], target))))
            elif target not in finished:
                cycles(target, (*stack, target))
        finished.add(path)

    cycles(module_path, (module_path,))
    if size > MAX_RESOLVED_CHARS or expansions > MAX_EXPANSIONS or visited > MAX_VISITED_LINES:
        add(_issue("context_budget", module_path, 1, module_path,
                   f"expansion exceeds {MAX_RESOLVED_CHARS} characters, {MAX_EXPANSIONS} copies or "
                   f"{MAX_VISITED_LINES} lines; no partial program is used"))
    if not main.has_loan_prompt:
        everything = [files[p] for p in [module_path, *used]]
        if not any(LOAN_PROMPT in text for text in everything):
            add(_issue("protocol_unsupported", module_path, 1, module_path,
                       "automated gap generation and loan contracts need the loan-processing-v1 protocol; "
                       "translation is generic and checked only on supplied test cases",
                       blocking=False))
    issues = list(found_issues.values())
    blocking_codes = sorted({i["code"] for i in issues if i["blocking"]})
    supported = not blocking_codes
    # Without any COPY the original text is used byte for byte.
    source = None if not supported else files[module_path] if not used else "\n".join(out) + "\n"
    return {"source": source, "source_map": _segments(refs) if supported else None,
            "used_files": [module_path, *dict.fromkeys(used)], "issues": cap_issues(issues),
            "blocking_codes": blocking_codes, "supported": supported, "visited_lines": visited}


def source_refs(source_map: list[dict] | None, lines: list[int]) -> list[dict]:
    """Map resolved line numbers back to file line ranges. Unmapped lines are left out, not guessed."""
    refs: list[dict] = []
    for number in lines:
        for seg in source_map or []:
            if seg["start"] <= number <= seg["end"]:
                original = seg["path_start"] + number - seg["start"]
                last = refs[-1] if refs else None
                if last and last["path"] == seg["path"] and last["end_line"] == original - 1:
                    last["end_line"] = original
                else:
                    refs.append({"path": seg["path"], "start_line": original, "end_line": original})
                break
    return refs
