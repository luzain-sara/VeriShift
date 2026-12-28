"""The supported JCL subset. Anything else is reported with its line, never approximated."""
import re

NAME = r"^[A-Z#$@][A-Z0-9#$@]{0,7}$"  # job, step, DD and program names
DSN = r"^(&&[A-Z#$@][A-Z0-9#$@]{0,7}|[A-Z#$@][A-Z0-9#$@-]{0,7}(\.[A-Z#$@][A-Z0-9#$@-]{0,7}){0,21})$"
MAX_STEPS = 50  # for one job here, and for the whole workflow in graph.py
MAX_OPERAND, MAX_ISSUES, MAX_DDS = 4_000, 50, 16

_IGNORED_EXEC = {"REGION", "TIME"}
_IGNORED_DD = {"SPACE", "UNIT", "DCB", "RECFM", "LRECL", "BLKSIZE", "VOL"}  # allocation only
_LIBRARIES = {"STEPLIB", "JOBLIB", "SYSLIB"}


def issue(code: str, message: str, path: str | None = None, line: int | None = None) -> dict:
    return {"code": code, "message": message, "path": path, "line": line}


def split(text: str) -> list[str]:
    """Top-level comma separated parameters; parentheses and quotes are kept together."""
    parts, depth, quoted, current = [], 0, False, ""
    for ch in text:
        if ch == "'":
            quoted = not quoted
        elif not quoted:
            depth += (ch == "(") - (ch == ")")
            if ch == "," and depth == 0:
                parts.append(current)
                current = ""
                continue
        current += ch
    return [*parts, current] if current else parts


def _operand(text: str) -> str:
    """The operand field ends at the first blank outside quotes; the rest is a comment."""
    quoted = False
    for i, ch in enumerate(text):
        if ch == "'":
            quoted = not quoted
        elif ch == " " and not quoted:
            return text[:i]
    return text


def statements(content: str):
    """Yield (name, operation, operand, line, inline_data_or_None)."""
    lines = content.splitlines()
    i = 0
    while i < len(lines):
        number, raw = i + 1, lines[i][:72].rstrip()
        i += 1
        if not raw or raw.startswith("//*") or raw == "/*":
            continue
        if raw == "//":
            return
        if not raw.startswith("//"):
            yield "", "?", raw, number, None
            continue
        match = re.match(r"//(\S*)\s+(\S+)\s*(.*)", raw)
        if not match:
            yield "", "?", raw, number, None
            continue
        name, operation, operand = match[1], match[2], _operand(match[3])
        while operand.endswith(",") and len(operand) <= MAX_OPERAND and i < len(lines) and re.match(r"//\s", lines[i]):
            operand += _operand(lines[i][2:72].strip())
            i += 1
        data = None
        if operation == "DD" and split(operand)[:1] in (["*"], ["DATA"]):
            body = []
            while i < len(lines) and not lines[i].startswith(("/*", "//")):
                body.append(lines[i])
                i += 1
            data = "".join(line + "\n" for line in body)
        yield name, operation, operand, number, data


def _params(operand: str) -> tuple[list[str], dict[str, str]]:
    positional, keyed = [], {}
    for part in split(operand):
        key, eq, value = part.partition("=")
        if eq and re.fullmatch(r"[A-Z]+", key):
            keyed[key] = value
        else:
            positional.append(part)
    return positional, keyed


def _condition(value: str) -> tuple[list[dict], bool, bool] | None:
    """(tests, even, only), or None when the COND value is not supported."""
    inner = value[1:-1] if value.startswith("(") and value.endswith(")") else value
    items = split(inner)
    if items and items[0].isdigit():
        items = [f"({inner})"]
    tests, even, only = [], False, False
    for item in items:
        if item in ("EVEN", "ONLY"):
            even, only = even or item == "EVEN", only or item == "ONLY"
            continue
        match = re.fullmatch(r"\((\d{1,4}),(GT|GE|EQ|LT|LE|NE)(?:,([A-Z#$@][A-Z0-9#$@]{0,7}))?\)", item)
        if not match or int(match[1]) > 4095:
            return None
        tests.append({"code": int(match[1]), "op": match[2], "step": match[3]})
    return tests, even, only


def parse(content: str, path: str) -> tuple[dict | None, list[dict]]:
    """One JCL file holding one job -> ({name, path, steps}, issues)."""
    job, step, issues = None, None, []

    def bad(message: str, line: int, code: str = "unsupported_jcl"):
        issues.append(issue(code, message, path, line))

    for name, operation, operand, line, data in statements(content):
        if len(operand) > MAX_OPERAND:
            bad("statement is too long", line)
            break
        if len(issues) >= MAX_ISSUES or (job and (len(job["steps"]) > MAX_STEPS
                                                  or (step and len(step["dds"]) > MAX_DDS))):
            bad("too many problems, steps or DD statements", line)
            break
        positional, keyed = _params(operand)
        if operation == "JOB":
            if job:
                bad("one JOB per file", line)
            elif not re.match(NAME, name):
                bad(f"invalid job name {name!r}", line)
            else:
                job = {"name": name, "path": path, "steps": []}
            for key in ("COND", "RESTART"):
                if key in keyed:
                    bad(f"JOB {key}= is not supported", line)
        elif job is None:
            bad("statement before a valid JOB statement", line)
        elif operation == "EXEC":
            program = keyed.pop("PGM", None)
            condition = keyed.pop("COND", None)
            extra = sorted(set(keyed) - _IGNORED_EXEC)
            step = {"name": name, "program": program, "dds": [], "cond": [], "even": False, "only": False,
                    "line": line}
            if not re.match(NAME, name):
                bad("every step needs a valid name", line)
            elif not program or positional:
                bad("only EXEC PGM= is supported (no procedures)", line)
            elif not re.match(NAME, program):
                bad(f"unsupported program name {program!r}", line)
            elif extra:
                bad("EXEC " + ", ".join(f"{k}=" for k in extra) + " is not supported", line)
            else:
                if condition is not None:
                    parsed = _condition(condition)
                    if parsed is None:
                        bad(f"COND={condition} is not supported", line)
                    else:
                        step["cond"], step["even"], step["only"] = parsed
                job["steps"].append(step)
        elif operation == "DD":
            if name in _LIBRARIES:
                continue  # where programs are loaded from; programs are resolved from the project
            if not name:
                bad("dataset concatenation is not supported", line)
            elif step is None:
                bad(f"DD {name} outside a step", line)
            elif not re.match(NAME, name):
                bad(f"unsupported DD name {name!r}", line)
            elif "SYSOUT" in keyed:  # printed output: captured as the step's stdout
                step["dds"].append({"dd": name, "mode": "sysout", "line": line})
            elif data is not None:
                step["dds"].append({"dd": name, "mode": "in", "inline": data, "line": line})
            else:
                dsn = keyed.pop("DSN", None) or keyed.pop("DSNAME", None)
                disposition = keyed.pop("DISP", None)
                extra = sorted(set(keyed) - _IGNORED_DD)
                if positional or extra or not dsn:
                    bad(f"DD {name}: unsupported parameters " + ", ".join(positional + extra), line)
                elif not re.match(DSN, dsn):
                    bad(f"DD {name}: unsupported dataset name {dsn!r} (GDGs and members are not supported)", line)
                elif not disposition:
                    bad(f"DD {name}: DISP= is required", line)
                else:
                    parts = split(disposition.strip("()"))
                    status, normal = parts[0] or "NEW", parts[1] if len(parts) > 1 else ""
                    mode = {"NEW": "out", "MOD": "append", "OLD": "in", "SHR": "in"}.get(status)
                    end = {"": "delete" if status == "NEW" else "keep", "DELETE": "delete", "PASS": "pass",
                           "KEEP": "keep", "CATLG": "keep"}.get(normal)
                    if dsn.startswith("&&") and normal in ("", "PASS"):
                        end = "pass"
                    if mode is None or end is None:
                        bad(f"DD {name}: DISP={disposition} is not supported", line)
                    else:
                        step["dds"].append({"dd": name, "dsn": dsn, "mode": mode, "disposition": end,
                                            "line": line})
        else:
            bad(f"{operation if operation != '?' else operand[:20]!r} statements are not supported", line)
    if job is None:
        issues.append(issue("unsupported_jcl", "no JOB statement", path, 1))
    elif not job["steps"]:
        issues.append(issue("unsupported_jcl", "the job has no executable step", path, 1))
        job = None
    return job, issues
