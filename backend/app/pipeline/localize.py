"""Point a differing output line at the COBOL statement that prints it, or say that it cannot be.

This locates where the line is displayed, not the cause of the difference."""
from .cobol_syntax import parse
from .extraction import _sites

MAX_DIFFS = 5


def _displays(cobol_source: str) -> list[tuple[str, int]]:
    """(leading literal, line) of every DISPLAY that starts with one."""
    try:
        program = parse(cobol_source)
        return [(s.operands[0].text, s.line) for _, s, _ in _sites(program)
                if s.verb == "DISPLAY" and s.operands and s.operands[0].kind == "lit" and s.operands[0].text.strip()]
    except (RecursionError, ValueError, KeyError, IndexError, StopIteration, AttributeError, TypeError):
        return []  # localization is then reported as unavailable


def differential_failures(cobol_source: str, failing: list) -> list[dict]:
    """What differed in each failing case, from the recorded execution results only."""
    displays = _displays(cobol_source)
    found = []
    for case in failing:
        differences = []
        for diff in case.diffs[:MAX_DIFFS]:
            lines = []
            if diff.channel == "stdout":
                # The COBOL line that printed: the reference's text decides, the candidate's only if it has none.
                text = diff.expected or diff.actual
                matching = [(label, at) for label, at in displays if text.startswith(label)]
                longest = max((len(label) for label, _ in matching), default=0)
                lines = sorted({at for label, at in matching if len(label) == longest})
            differences.append({"channel": diff.channel, "output_line": diff.line,
                                "expected": diff.expected[:200], "actual": diff.actual[:200],
                                "cobol_lines": lines,
                                "localization": "display_statement_with_this_label" if lines else "unavailable"})
        found.append({"test_case_id": case.test_case_id, "verdict": case.verdict, "differences": differences})
    return found
