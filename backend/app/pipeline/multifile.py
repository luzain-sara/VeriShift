"""Translating several linked COBOL programs into one Python bundle (app/bundle.py).

The model returns one source per program. The module names, the bundle text and the whole-text line
numbers are made here, and the result is checked against the COBOL CALL graph before it is used."""
from __future__ import annotations

import ast
import keyword
import sys

from pydantic import Field

from .. import bundle
from ..projects.dependencies import LinkedProgram
from .contracts import (Budget, Contract, GeminiGateway, Modernization, RuleContract,
                        UnsupportedConstruct)
from .intelligence import IntelligenceError, _anchored, _numbered


class ModuleTranslation(Contract):
    path: str = Field(min_length=1)
    source: str = Field(min_length=1, max_length=200_000)


class LinkedRule(RuleContract):
    """A rule as the model returns it. It quotes its Python lines, because a model cannot count them reliably."""
    python_first: str
    python_last: str


QUOTES = {"python_first", "python_last"}


class LinkedModernization(Contract):
    explanation: str = Field(min_length=1)
    modules: tuple[ModuleTranslation, ...] = Field(min_length=1, max_length=bundle.MAX_FILES)
    rules: tuple[LinkedRule, ...]
    unsupported_constructs: tuple[UnsupportedConstruct, ...] = ()
    uncertainties: tuple[str, ...] = ()


def quoted_lines(rule: LinkedRule, source: list[str]) -> tuple[int, ...]:
    """The module lines from the quoted first line to the quoted last one. Never picks between matches."""
    first, last = rule.python_first.strip(), rule.python_last.strip()
    if not first and not last and not rule.python_lines:
        return ()  # no Python for this rule; reported as a missing mapping
    starts = [n for n, line in enumerate(source, 1) if first and line.strip() == first]
    ends = [n for n, line in enumerate(source, 1) if last and starts and n >= starts[0] and line.strip() == last]
    if len(starts) != 1 or len(ends) != 1:
        raise IntelligenceError("source_mapping", "A rule's quoted Python lines are missing or ambiguous "
                                                  "in its program's module.")
    return tuple(range(starts[0], ends[0] + 1))


def module_paths(programs: list[LinkedProgram]) -> dict[str, str]:
    """{PROGRAM-ID: module file}. Derived from the name alone, so the same COBOL always maps the same way."""
    paths: dict[str, str] = {}
    for program in programs:
        name = program.name.lower().replace("-", "_")
        if (not name.isidentifier() or not name.isascii() or keyword.iskeyword(name)
                or name in sys.stdlib_module_names or bundle.is_device_name(name)):
            name = "cobol_" + name
        if not name.isidentifier() or f"{name}.py" in paths.values():
            raise IntelligenceError("module_names", "Program names do not give distinct Python module names.")
        paths[program.name] = f"{name}.py"
    return paths


def instructions(behaviour: str) -> str:
    return (
        "Translate this application of several linked COBOL programs into Python modules, one module for each "
        "entry of `programs`, using exactly its `path`. Return each module's code in `modules`, without any "
        "'# verishift:' line and without `from __future__`. The first program is the entry: its module runs as "
        "the script. Every other module is only imported, must produce no output or input on import, and "
        "exposes functions for its caller. A module imports exactly the modules listed in its `imports`, "
        "absolutely and by module name, and nothing else local. Working-storage of a called program keeps its "
        "values between CALLs. Changes a called program makes to BY REFERENCE parameters must reach the "
        "caller. GOBACK returns to the caller; STOP RUN ends the whole application from any module. "
        "Each rule's cobol_lines must lie within one program's lines; list every line of the rule, not only the "
        "first and last. Set python_first and python_last to the exact text of the first and last line that "
        "implement the rule in that program's module, choosing lines whose text occurs once there, and leave "
        "python_lines empty. "
        + behaviour.replace("Generate a single Python 3.11 standard-library-only stdin/stdout program",
                            "The application as a whole is a Python 3.11 standard-library-only stdin/stdout program"))


def _local_imports(tree: ast.AST, local: set[str]) -> set[str]:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module.split(".")[0])
    return found & local


def assemble(result: LinkedModernization, programs: list[LinkedProgram]) -> Modernization:
    """The checked bundle, with rules renumbered to lines of the whole text."""
    paths = module_paths(programs)
    sources = {module.path: module.source for module in result.modules}
    if len(sources) != len(result.modules) or set(sources) != set(paths.values()):
        raise IntelligenceError("module_mapping", "The translation does not hold exactly one module per program.")
    local = {path[:-3] for path in paths.values()}
    text = [f"# verishift: python-bundle entry={paths[programs[0].name]}"]
    offsets, module_lines = {}, {}
    for program in programs:
        path = paths[program.name]
        lines = sources[path].rstrip().splitlines()
        if any(line.lstrip().startswith("# verishift:") for line in lines):
            raise IntelligenceError("module_mapping", "A translated module contains a bundle marker line.")
        try:  # alone: an unclosed string here could be closed by the next module in the joined text
            tree = ast.parse("\n".join(lines), feature_version=(3, 11))
        except (SyntaxError, ValueError, RecursionError):
            raise IntelligenceError("candidate_syntax", "A translated module is not valid Python 3.11.") from None
        if _local_imports(tree, local) != {paths[callee][:-3] for callee in program.calls}:
            raise IntelligenceError("module_dependencies", "Module imports do not match the COBOL CALL graph.")
        text.append(f"# verishift: file={path}")
        offsets[path], module_lines[path] = len(text), lines
        text.extend(lines)
    candidate = "\n".join(text) + "\n"
    try:
        entry, files = bundle.parse(candidate)
    except bundle.BundleError:
        raise IntelligenceError("module_mapping", "The translated modules do not form a valid bundle.") from None
    if entry != paths[programs[0].name] or list(files) != list(paths.values()):
        raise IntelligenceError("module_mapping", "The translated modules do not form the expected bundle.")

    rules, seen = [], set()
    for rule in result.rules:
        owner = next((p for p in programs
                      if p.start <= rule.cobol_lines[0] and rule.cobol_lines[-1] <= p.end), None)
        if owner is None:
            raise IntelligenceError("source_mapping", "A rule's COBOL lines do not lie within one program.")
        path = paths[owner.name]
        python_lines = quoted_lines(rule, module_lines[path]) if isinstance(rule, LinkedRule) else rule.python_lines
        if python_lines and python_lines[-1] > len(module_lines[path]):
            raise IntelligenceError("source_mapping", "A rule's Python lines lie outside its program's module.")
        identifier = rule.id if rule.id not in seen else f"{owner.name}-{rule.id}"
        seen.add(identifier)
        rules.append(RuleContract.model_validate(rule.model_dump(exclude=QUOTES) | {
            "id": identifier, "python_lines": tuple(offsets[path] + n for n in python_lines)}))
    return Modernization(explanation=result.explanation, candidate=candidate, rules=tuple(rules),
                         unsupported_constructs=result.unsupported_constructs,
                         uncertainties=(*result.uncertainties, correspondence(programs, paths),
                                        "Rule anchors in a multi-module candidate are chosen by the model; review "
                                        "them."))


def correspondence(programs: list[LinkedProgram], paths: dict[str, str]) -> str:
    return "Module correspondence: " + "; ".join(
        f"{p.name} (COBOL lines {p.start}-{p.end}) -> {paths[p.name]}"
        + (" [entry]" if p is programs[0] else "")
        + (f", calls {', '.join(p.calls)}" if p.calls else "") for p in programs) + "."


def correspondence_note(programs: list[LinkedProgram], candidate: str) -> str | None:
    """The same note for any later verification, while the bundle still has one module per program."""
    try:
        paths = module_paths(programs)
    except IntelligenceError:
        return None
    layout = bundle.layout(candidate)
    if layout is None or layout != (paths[programs[0].name], tuple(paths.values())):
        return None
    return correspondence(programs, paths)


def translate(prompt_for, behaviour: str, programs: list[LinkedProgram], data: dict, cobol: str, check, *,
              gemini: GeminiGateway, budget: Budget, max_tokens: int) -> Modernization:
    paths = module_paths(programs)
    data = data | {"programs": [{"program": p.name, "path": paths[p.name], "cobol_lines": [p.start, p.end],
                                 "imports": [paths[c] for c in p.calls]} for p in programs]}
    result = gemini.generate(prompt_for(instructions(behaviour), data), LinkedModernization,
                             budget=budget, max_tokens=max_tokens)
    modules = [{"path": m.path, "source": _numbered(m.source.rstrip())} for m in result.modules]
    return _anchored(result, lambda translated: check(assemble(translated, programs)), modules, cobol,
                     gemini=gemini, budget=budget)
