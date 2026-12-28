"""Member 2 parser: a project snapshot -> the shared WorkflowGraph (docs/v2/WORKFLOW_CONTRACT.md).

Only what JCL or the manifest states, or what dataset use shows (marked inferred). Everything that
cannot be represented goes into graph.unsupported, which pipeline.workflow.prepare rejects."""
import json
import re
from typing import NamedTuple

from pydantic import ValidationError

from ..pipeline.workflow import PreparedWorkflow, WorkflowRejected, prepare
from ..pipeline.workflow_contracts import WorkflowGraph
from ..projects.dependencies import scan
from ..projects.ingest import PROGRAM_SUFFIXES
from . import jcl

MANIFEST = "manifest.json"  # schema_version "1", written by VeriShift Connect
MAX_JOBS = 16
_MIRROR = {"GT": "lt", "GE": "le", "LT": "gt", "LE": "ge", "EQ": "eq", "NE": "ne"}  # "code op rc" as "rc ? code"
_MODES = {"out": "out", "append": "mod", "in": "in"}


class Intake(NamedTuple):
    prepared: PreparedWorkflow | None
    defaults: dict[str, str]    # external dataset -> content of the project's data file
    problems: list[str]


def _manifest(files: dict[str, str], problems: list[str]) -> dict | None:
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
                 "after": [str(a) for a in j.get("after", [])][:MAX_JOBS], "max_rc": j.get("max_rc"),
                 "steps": [{"name": s["name"], "program": s.get("program"),
                            "datasets": {d["name"]: d["dataset"] for d in s.get("dd", []) if d.get("dataset")}}
                           for s in j["steps"]]} for j in data["jobs"]]
        datasets = {str(d["name"]): (d["role"], base + d["file"] if d.get("file") else None)
                    for d in data.get("datasets", [])}
        links = {(str(k["from"]), str(k["to"]), str(k["dataset"])) for k in data.get("links", [])}
        unresolved = [str(u)[:300] for u in data.get("unresolved", [])][:50]
    except (ValueError, KeyError, TypeError, AttributeError):
        problems.append(f'{path}: not a schema_version "1" workflow manifest')
        return None
    return {"path": path, "jobs": sorted(jobs, key=lambda j: j["order"]), "datasets": datasets,
            "links": links, "unresolved": unresolved}


def _name(job: dict, dsn: str) -> str:
    return f"{job['name']}.{dsn}" if dsn.startswith("&&") else dsn


def _data_links(jobs: list[dict]) -> dict[tuple[str, str, str], dict]:
    """(writer job, reader job, dataset) -> the reading DD, as the JCL itself says it."""
    writers: dict[str, set] = {}
    readers: dict[str, dict] = {}
    for job in jobs:
        for step in job["steps"]:
            for dd in step["dds"]:
                if dd.get("dsn") and not dd["dsn"].startswith("&&"):
                    if dd["mode"] == "in":
                        readers.setdefault(dd["dsn"], {}).setdefault(job["name"], (job, dd))
                    else:
                        writers.setdefault(dd["dsn"], set()).add(job["name"])
    return {(a, b, dsn): {"path": job["path"], "start_line": dd["line"], "end_line": dd["line"]}
            for dsn in sorted(writers.keys() & readers.keys())
            for a in sorted(writers[dsn]) for b, (job, dd) in readers[dsn].items() if a != b}


def _check_against_jcl(manifest: dict, jobs: list[dict], links: dict, problems: list[str]) -> None:
    """The manifest's dependencies are inferred, so every claim is compared with the JCL."""
    path = manifest["path"]
    problems += [f"{path}: unresolved dependency: {text}" for text in manifest["unresolved"]]
    declared = {j["jcl"]: j for j in manifest["jobs"]}
    order = {j["name"]: j["order"] for j in manifest["jobs"]}
    for job in jobs:
        entry = declared[job["path"]]
        if entry["name"] != job["name"]:
            problems.append(f"{path}: {job['path']} holds job {job['name']}, not {entry['name']}")
        said = [(s["name"], s["program"], s["datasets"]) for s in entry["steps"]]
        real = [(s["name"], s["program"], {d["dd"]: d["dsn"] for d in s["dds"] if d.get("dsn")})
                for s in job["steps"]]
        if said != real:
            problems.append(f"{path}: the steps or datasets listed for {job['name']} differ from its JCL")
    for source, target, dsn in sorted(manifest["links"] - set(links)):
        problems.append(f"{path}: link {source} -> {target} on {dsn} is not in the JCL")
    for source, target, dsn in sorted(set(links) - manifest["links"]):
        problems.append(f"{path}: the JCL passes {dsn} from {source} to {target}, which the links do not list")
    for source, target, dsn in sorted(links):
        if order.get(source, 0) >= order.get(target, 0):
            problems.append(f"{path}: {target} is ordered before {source}, which writes {dsn}")


def _condition(job: str, earlier: list[str], tests: list[dict]) -> dict | None:
    """COND= says when to bypass; run_when says when to run, so it is negated."""
    bypass = [{"step": name, "relation": _MIRROR[t["op"]], "value": t["code"]} for t in tests
              for name in ([f"{job}.{t['step']}"] if t["step"] else earlier)]
    if not bypass:
        return None
    return {"not_of": bypass[0] if len(bypass) == 1 else {"any_of": bypass}}


def _stable_order(jobs: list[dict], links: dict) -> list[dict]:
    before = {j["name"]: {a for a, b, _ in links if b == j["name"]} for j in jobs}
    done, result, pending = set(), [], list(jobs)
    while pending:
        ready = next((j for j in pending if before[j["name"]] <= done), pending[0])  # cycle: prepare rejects
        pending.remove(ready)
        done.add(ready["name"])
        result.append(ready)
    return result


def build_graph(files: dict[str, str]) -> tuple[WorkflowGraph | None, dict[str, str], list[str]]:
    """(graph, default external datasets, problems that leave no graph to check)."""
    problems: list[str] = []
    jcl_paths = sorted(p for p in files if p.casefold().endswith(".jcl"))
    manifest = _manifest(files, problems)
    listed = manifest["jobs"] if manifest else [{"jcl": p} for p in jcl_paths]
    if not listed:
        return None, {}, [*problems, "no JCL job in the project"]
    if len(listed) > MAX_JOBS or len({e["jcl"] for e in listed}) != len(listed):
        return None, {}, [*problems, f"at most {MAX_JOBS} jobs, each with its own JCL file"]
    jobs = []
    for entry in listed:
        if entry["jcl"] not in files:
            problems.append(f"JCL file {entry['jcl']} is not in the project")
            continue
        job, found = jcl.parse(files[entry["jcl"]], entry["jcl"])
        problems += [f"{i['path']}:{i['line']}: {i['message']}" for i in found]
        if job:
            jobs.append({**job, "after": entry.get("after", []), "max_rc": entry.get("max_rc")})
    if not jobs or len(jobs) != len(listed):
        return None, {}, problems or ["no supported JCL job"]
    if sum(len(j["steps"]) for j in jobs) > MAX_STEPS_TOTAL:
        return None, {}, [*problems, f"at most {MAX_STEPS_TOTAL} steps in one workflow"]

    links = _data_links(jobs)
    if manifest:
        _check_against_jcl(manifest, jobs, links, problems)
        problems += [f"{p}: JCL file is not listed in the manifest"
                     for p in jcl_paths if p not in {e["jcl"] for e in listed}]
    else:
        jobs = _stable_order(jobs, links)

    declared: dict[str, list[str]] = {}
    for path, content in files.items():
        if path.casefold().endswith(PROGRAM_SUFFIXES):
            for name, _ in scan(content).program_ids:
                declared.setdefault(name, []).append(path)

    datasets: dict[str, dict] = {}
    written: set[str] = set()
    deleted: set[str] = set()
    graph_jobs = []
    for job in jobs:
        steps, earlier = [], []
        for step in job["steps"]:
            step_id = f"{job['name']}.{step['name']}"
            found = sorted(declared.get(step["program"], []))
            if len(found) > 1:
                problems.append(f"{step_id}: program {step['program']} is defined in {', '.join(found)}")
            bindings = []
            for dd in step["dds"]:
                ref = {"path": job["path"], "start_line": dd["line"], "end_line": dd["line"]}
                if dd["mode"] == "sysout":
                    bindings.append({"dd": dd["dd"], "mode": "sysout", "ref": ref})
                    continue
                if dd.get("inline") is not None:
                    name = f"{step_id}.{dd['dd']}"
                    datasets[name] = {"name": name, "content": dd["inline"]}
                else:
                    name = _name(job, dd["dsn"])
                    datasets.setdefault(name, {"name": name})
                    if name in deleted:
                        problems.append(f"{step_id}: reads {name}, which an earlier step deletes (DISP)")
                    if dd["mode"] != "in":
                        written.add(name)
                    if dd["disposition"] == "delete":
                        deleted.add(name)
                mode = "stdin" if dd["dd"] == "SYSIN" else _MODES[dd["mode"]]
                bindings.append({"dd": dd["dd"], "dataset": name, "mode": mode, "ref": ref})
            when = _condition(job["name"], earlier, step["cond"])
            steps.append({"id": step_id, "program": step["program"],
                          "source_path": found[0] if len(found) == 1 else None,
                          "ref": {"path": job["path"], "start_line": step["line"], "end_line": step["line"]},
                          "bindings": bindings, "run_when": when,
                          "after_abend": "only" if step["only"] else "even" if step["even"] else "skip"})
            earlier.append(step_id)
        graph_jobs.append({"id": job["name"], "steps": steps,
                           "ref": {"path": job["path"], "start_line": 1, "end_line": 1}})

    defaults: dict[str, str] = {}
    for name, dataset in datasets.items():
        role, file = (manifest["datasets"].get(name, (None, None)) if manifest else (None, None))
        external = role == "input" if manifest else name not in written and "content" not in dataset
        if external:
            dataset["external"] = True
            if file in files:
                defaults[name] = files[file]

    limits = {j["name"]: j["max_rc"] for j in jobs}
    edges: dict[tuple[str, str], dict] = {}
    for (source, target, dsn), ref in links.items():
        edge = edges.setdefault((source, target), {
            "before": source, "after": target, "kind": "dataset", "detail": dsn, "inferred": True,
            "max_return_code": limits[target]})
        if dsn not in edge["detail"].split(", "):
            edge["detail"] += f", {dsn}"
    for job in jobs:
        for source in job["after"]:
            edges[source, job["name"]] = {"before": source, "after": job["name"], "kind": "declared",
                                          "detail": "stated in the manifest", "max_return_code": job["max_rc"]}
    try:
        graph = WorkflowGraph.model_validate_json(json.dumps({
            "name": "workflow", "jobs": graph_jobs, "datasets": list(datasets.values()),
            "dependencies": list(edges.values()), "unsupported": problems[:50]}))
    except ValidationError as error:
        first = error.errors()[0]
        return None, {}, [*problems, f"{'.'.join(map(str, first['loc']))}: {first['msg']}"]
    return graph, defaults, []


MAX_STEPS_TOTAL = jcl.MAX_STEPS


def intake(files: dict[str, str]) -> Intake:
    """Parse, then run every check of the shared planner. No model call, nothing executed."""
    graph, defaults, problems = build_graph(files)
    if graph is None:
        return Intake(None, {}, problems[:50])
    try:
        return Intake(prepare(graph, files), defaults, [])
    except WorkflowRejected as rejected:
        return Intake(None, defaults, list(rejected.problems)[:50])
