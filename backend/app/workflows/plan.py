"""Build the original plan from a project snapshot, and validate any plan (either lane)."""
import json
import re

from pydantic import ValidationError

from ..projects.dependencies import resolve_module, scan
from ..projects.ingest import COPYBOOK_SUFFIXES, PROGRAM_SUFFIXES
from . import jcl
from .jcl import issue
from .model import DSN, MAX_JOBS, Plan

MANIFEST = "manifest.json"  # schema_version "1", written by VeriShift Connect
_ASSIGN = re.compile(r"\bSELECT\s+(?:OPTIONAL\s+)?[A-Z0-9-]+\s+ASSIGN\s+(?:TO\s+)?(\S+)", re.IGNORECASE)
# one line at a time and no adjacent repeats of the same characters, so matching stays linear
_DATA_ITEM = re.compile(r"(?:\d{6})?[ \t]*\d\d[ \t]+([A-Za-z0-9-]+)(?=[ \t.]|$)")


def _files_opened(source: str) -> list[tuple[str, bool]]:
    """[(DD name, held in a variable)] for each distinct ASSIGN of one program."""
    declared = {m[1].upper() for line in source.splitlines() if (m := _DATA_ITEM.match(line.lstrip(" \t")))}
    found = {}
    for match in _ASSIGN.finditer(source):
        target = match[1].rstrip(".")
        quoted = target[:1] in "\"'"
        name = target.strip("\"'").upper()[:64]
        # unquoted, GnuCOBOL takes the word as the external name unless it is a data item
        found[name] = not quoted and name in declared
    return list(found.items())[:32]


def ordered(jobs: list) -> tuple[list, list[str]]:
    """Jobs in dependency order (declaration order breaks ties) and the names left in a cycle."""
    done, result, pending = set(), [], list(jobs)
    while pending:
        ready = next((j for j in pending if set(j.after) <= done), None)
        if ready is None:
            return result + pending, [j.name for j in pending]
        pending.remove(ready)
        done.add(ready.name)
        result.append(ready)
    return result, []


def validate(plan: Plan) -> list[dict]:
    """Structural checks that hold for the original and the modernized plan alike."""
    found: list[dict] = []

    def add(code, message, job=None, line=None):
        found.append(issue(code, message, job.path if job else None, line))

    names = [j.name for j in plan.jobs]
    for name in sorted({n for n in names if names.count(n) > 1}):
        add("duplicate_identifier", f"job {name} is declared twice")
    for job in plan.jobs:
        for other in job.after:
            if other not in names:
                add("unresolved_dependency", f"job {job.name} runs after unknown job {other}", job)
    if any(f["code"] in ("duplicate_identifier", "unresolved_dependency") for f in found):
        return found
    jobs, cycle = ordered(plan.jobs)
    if cycle:
        add("dependency_cycle", "job dependency cycle involving " + ", ".join(cycle))
        return found

    ancestors: dict[str, set] = {}
    for job in jobs:
        ancestors[job.name] = set(job.after).union(*(ancestors[a] for a in job.after))
    for dsn in plan.inputs:
        if not re.match(DSN, dsn) or dsn.startswith("&&"):
            add("invalid_dataset", f"invalid input dataset name {dsn!r}")
    producers: dict[tuple, list] = {}  # (scope, dsn) -> [(job, step index, binding)]
    for job in jobs:
        for index, step in enumerate(job.steps):
            for dd in step.dds:
                if dd.mode != "in" and dd.dsn:
                    scope = job.name if dd.dsn.startswith("&&") else ""
                    producers.setdefault((scope, dd.dsn), []).append((job, index, dd))
    for (_, dsn), made in producers.items():
        if sum(1 for _, _, dd in made if dd.mode == "out") > 1 or (
                dsn in plan.inputs and any(dd.mode == "out" for _, _, dd in made)):
            add("ambiguous_producer", f"dataset {dsn} is created more than once", made[-1][0], made[-1][2].line)

    for job in jobs:
        steps = [s.name for s in job.steps]
        for name in sorted({n for n in steps if steps.count(n) > 1}):
            add("duplicate_identifier", f"step {name} appears twice in job {job.name}", job)
        for index, step in enumerate(job.steps):
            dd_names = [d.dd for d in step.dds]
            if len(set(dd_names)) != len(dd_names):
                add("duplicate_identifier", f"a DD name appears twice in step {step.name}", job, step.line)
            for test in step.cond:
                if test.step and test.step not in steps[:index]:
                    add("unresolved_dependency", f"COND refers to {test.step}, not an earlier step", job, step.line)
            for dd in step.dds:
                if dd.inline is not None:
                    if dd.mode != "in":
                        add("invalid_dataset", f"DD {dd.dd}: inline data is input only", job, dd.line)
                    continue
                if not dd.dsn:
                    add("invalid_dataset", f"DD {dd.dd} has no dataset", job, dd.line)
                    continue
                if dd.mode == "out":
                    continue
                scope = job.name if dd.dsn.startswith("&&") else ""
                made = [(j, i, d) for j, i, d in producers.get((scope, dd.dsn), []) if d is not dd]
                earlier = [d for j, i, d in made
                           if (j.name == job.name and i < index) or j.name in ancestors[job.name]]
                if dd.dsn in plan.inputs or dd.mode == "append":
                    continue
                if not earlier:
                    add("unknown_scheduler_dependency" if made else "missing_input_dataset",
                        f"step {job.name}.{step.name} reads {dd.dsn}, " +
                        ("but no dependency guarantees it is created first" if made else
                         "which no step creates and the inputs do not list"), job, dd.line)
                elif earlier[-1].disposition == "delete" or (
                        earlier[-1].disposition == "pass" and not any(
                            d is earlier[-1] for j, _, d in made if j.name == job.name)):
                    add("missing_input_dataset",
                        f"{dd.dsn} is not kept for step {job.name}.{step.name}", job, dd.line)
    return found


def _manifest(files: dict[str, str], issues: list) -> dict | None:
    """Connect's manifest, with paths made relative to the snapshot. None: the project has none."""
    path = next((p for p in sorted(files, key=lambda p: (p.count("/"), p))
                 if p.rsplit("/", 1)[-1] == MANIFEST), None)
    if path is None:
        return None
    base = path[:-len(MANIFEST)]
    try:
        data = json.loads(files[path])
        if str(data["schema_version"]) != "1":
            raise ValueError
        jobs = [{"name": str(j["name"]), "order": int(j["order"]), "jcl": base + j["jcl"],
                 "after": [str(a) for a in j.get("after", [])], "max_rc": j.get("max_rc", 0),
                 "steps": [{"name": s["name"], "program": s.get("program"),
                            "datasets": {d["name"]: d["dataset"] for d in s.get("dd", []) if d.get("dataset")}}
                           for s in j["steps"]]} for j in data["jobs"]]
        datasets = {str(d["name"]): (d["role"], base + d["file"] if d.get("file") else None)
                    for d in data.get("datasets", [])}
        links = {(str(k["from"]), str(k["to"]), str(k["dataset"])) for k in data.get("links", [])}
        unresolved = [str(u)[:300] for u in data.get("unresolved", [])][:50]
    except (ValueError, KeyError, TypeError, AttributeError):
        issues.append(issue("invalid_manifest", 'not a schema_version "1" workflow manifest', path, 1))
        jobs, datasets, links, unresolved = [], {}, set(), []
    return {"path": path, "jobs": sorted(jobs, key=lambda j: j["order"]), "datasets": datasets,
            "links": links, "unresolved": unresolved}


def _data_links(jobs: list[dict]) -> set[tuple[str, str, str]]:
    """(writer job, reader job, dataset) as the JCL itself says it."""
    writers: dict[str, set] = {}
    readers: dict[str, set] = {}
    for job in jobs:
        for step in job["steps"]:
            for dd in step["dds"]:
                if dd.get("dsn") and not dd["dsn"].startswith("&&"):
                    (readers if dd["mode"] == "in" else writers).setdefault(dd["dsn"], set()).add(job["name"])
    return {(a, b, dsn) for dsn in writers.keys() & readers.keys()
            for a in writers[dsn] for b in readers[dsn] if a != b}


def _check_against_jcl(manifest: dict, jobs: list[dict], issues: list) -> None:
    """The manifest's dependencies are inferred, so every claim is compared with the JCL."""
    path = manifest["path"]

    def mismatch(message):
        issues.append(issue("manifest_mismatch", message, path, 1))

    for text in manifest["unresolved"]:
        issues.append(issue("unknown_scheduler_dependency", "unresolved in the manifest: " + text, path, 1))
    declared = {j["jcl"]: j for j in manifest["jobs"]}
    order = {j["name"]: j["order"] for j in manifest["jobs"]}
    for job in jobs:
        entry = declared[job["path"]]
        if entry["name"] != job["name"]:
            mismatch(f"{job['path']} holds job {job['name']}, not {entry['name']}")
        said = [(s["name"], s["program"], s["datasets"]) for s in entry["steps"]]
        real = [(s["name"], s["program"], {d["dd"]: d["dsn"] for d in s["dds"] if d.get("dsn")})
                for s in job["steps"]]
        if said != real:
            mismatch(f"the steps or datasets listed for {job['name']} differ from its JCL")
    real_links = _data_links(jobs)
    for source, target, dsn in sorted(manifest["links"] - real_links):
        mismatch(f"link {source} -> {target} on {dsn} is not in the JCL")
    for source, target, dsn in sorted(real_links - manifest["links"]):
        mismatch(f"the JCL passes {dsn} from {source} to {target}, which the links do not list")
    for source, target, dsn in sorted(real_links):
        if order.get(source, 0) >= order.get(target, 0):
            mismatch(f"{target} is ordered before {source}, which writes {dsn}")


def build(files: dict[str, str]) -> dict:
    """{plan, sources: {program: resolved COBOL}, programs: {program: path}, inputs: {dataset: text},
    issues, supported}."""
    issues: list[dict] = []
    jcl_paths = sorted(p for p in files if p.casefold().endswith(".jcl"))
    manifest = _manifest(files, issues)
    if manifest is None and len(jcl_paths) > 1:
        issues.append(issue("unknown_scheduler_dependency",
                            f"several JCL files and no {MANIFEST}: the job order is unknown"))
    listed = manifest["jobs"] if manifest else [{"jcl": p} for p in jcl_paths]
    if len(listed) > MAX_JOBS or len({e["jcl"] for e in listed}) != len(listed):
        issues.append(issue("invalid_manifest", f"at most {MAX_JOBS} jobs, each with its own JCL file",
                            manifest and manifest["path"], 1))
        listed, manifest = [], None
    jobs = []
    for entry in listed:
        if entry["jcl"] not in files:
            issues.append(issue("unresolved_dependency", f"JCL file {entry['jcl']} is not in the snapshot",
                                manifest and manifest["path"], 1))
            continue
        job, found = jcl.parse(files[entry["jcl"]], entry["jcl"])
        issues += found
        if job:
            jobs.append({**job, "max_rc": entry.get("max_rc", 0),
                         "after": list(entry.get("after", []))})
    inputs, defaults = [], {}
    if manifest:
        _check_against_jcl(manifest, jobs, issues)
        for source, target, _ in sorted(_data_links(jobs)):
            for job in jobs:
                if job["name"] == target and source not in job["after"]:
                    job["after"].append(source)
        for dsn, (role, file) in manifest["datasets"].items():
            if role == "input":
                inputs.append(dsn)
                if file in files:
                    defaults[dsn] = files[file]
        named = {e["jcl"] for e in manifest["jobs"]}
        issues += [issue("unknown_scheduler_dependency", "JCL file is not listed in the manifest", p, 1)
                   for p in jcl_paths if p not in named]
    manifest_path = manifest["path"] if manifest else ""

    declared: dict[str, list[str]] = {}
    for path, content in files.items():
        if path.casefold().endswith(PROGRAM_SUFFIXES):
            for name, _ in scan(content).program_ids:
                declared.setdefault(name, []).append(path)
    sources, programs, opened, refused, cache = {}, {}, {}, set(), {}
    for job in jobs:
        for step in job["steps"]:
            name = step["program"]
            found = sorted(declared.get(name, []))
            if len(found) != 1:
                issues.append(issue("ambiguous_program" if found else "missing_program",
                                    f"PGM={name}: " + (", ".join(found) if found else "no program in the project"),
                                    job["path"], step["line"]))
                continue
            if name in refused:
                continue
            if name not in sources:
                module = resolve_module(files, found[0], cache)
                if not module["supported"]:
                    refused.add(name)
                    issues += [issue(i["code"], i["message"], i["path"], i["line"])
                               for i in module["issues"] if i["blocking"]][:20]
                    continue
                sources[name], programs[name] = module["source"], found[0]
                opened[name] = _files_opened(module["source"])
            # every file the program opens must be bound by a DD of the step
            bound = {d["dd"] for d in step["dds"]}
            for dd, variable in opened[name]:
                if variable:
                    issues.append(issue("unsupported_construct", f"{name}: the file name is held in a variable "
                                        f"({dd}), which cannot be bound to a DD", programs[name], 1))
                elif dd not in bound:
                    issues.append(issue("missing_dd", f"{name} opens {dd}, which step "
                                        f"{job['name']}.{step['name']} does not define", job["path"], step["line"]))

    plan = None
    if not jobs:
        issues.append(issue("no_workflow", "no supported JCL job in the snapshot"))
    else:
        try:
            plan = Plan(name="workflow", inputs=inputs, jobs=jobs)
        except ValidationError as error:
            first = error.errors()[0]
            issues.append(issue("invalid_manifest", f"{'.'.join(map(str, first['loc']))}: {first['msg']}",
                                manifest_path or None, 1))
    if plan:
        issues += validate(plan)
        plan.jobs = ordered(plan.jobs)[0] if not any(i["code"] == "unresolved_dependency" for i in issues) else plan.jobs
    return {"plan": plan, "sources": sources, "programs": programs, "inputs": defaults,
            "issues": issues[:200],
            "supported": plan is not None and not issues}
