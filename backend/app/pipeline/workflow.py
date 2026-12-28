"""Workflow modernization: check the parsed job graph, plan the target workflow, translate each program.

Everything that can be decided without a model is decided first, so an unsupported or unresolved
workflow costs no model call. Nothing here executes a program."""
from __future__ import annotations

import ast
import re
from collections.abc import Callable, MutableMapping
from typing import NamedTuple

from .. import bundle
from ..projects.dependencies import _tokens, detect_format, resolve_module, source_refs
from .contracts import Budget, GeminiGateway, GenericProtocol, Modernization, source_sha256
from .intelligence import IntelligenceError, modernize
from .workflow_contracts import (DD_NAME, PlanStep, ProgramModule, ProgramSource, SourceRef, Step,
                                 WorkflowCandidate, WorkflowGraph, WorkflowPlan, WorkflowRule,
                                 canonical_sha256)

PROMPT_VERSION = "workflow-3"
MAX_PROGRAMS = 12
_READS, _WRITES = {"in", "inout", "stdin"}, {"out", "mod", "inout"}


class WorkflowRejected(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("Workflow rejected: " + "; ".join(problems))
        self.problems = tuple(problems)


class CobolFile(NamedTuple):
    dd: str
    organization: str
    opens: frozenset


class PreparedWorkflow(NamedTuple):
    graph: WorkflowGraph
    plan: WorkflowPlan
    programs: tuple[ProgramSource, ...]
    files: dict[str, tuple[CobolFile, ...]]     # program -> the files it assigns


def cobol_files(source: str) -> tuple[list[CobolFile], list[str]]:
    """The SELECT ... ASSIGN entries of a resolved source with their OPEN modes, and what is unsupported.
    Only a fixed DD name is accepted: a file name held in a data item is known only at run time."""
    tokens = list(_tokens(source.splitlines(), detect_format(source)[0]))
    words = [t.text.upper() if t.kind == "word" else t.text if t.kind == "literal" else "." for t in tokens]
    data_names = {words[i + 1] for i, w in enumerate(words[:-1]) if re.fullmatch(r"\d\d", w)}
    selects: dict[str, tuple[str, str]] = {}
    opens: dict[str, set] = {}
    problems: list[str] = []
    for i, word in enumerate(words):
        if word != "SELECT" or tokens[i].kind != "word":
            continue
        end = words.index(".", i) if "." in words[i:] else len(words)
        clause = words[i + 1:end]
        if clause[:1] == ["OPTIONAL"]:
            clause = clause[1:]
        if "ASSIGN" not in clause:
            continue
        name, rest = clause[0], clause[clause.index("ASSIGN") + 1:]
        if rest[:1] == ["TO"]:
            rest = rest[1:]
        dd = rest[0] if rest else ""
        if not re.fullmatch(DD_NAME, dd) or dd in data_names or bundle.is_device_name(dd.lower()):
            problems.append(f"file {name}: ASSIGN {dd or '?'} is not a fixed DD name")
            continue
        if {"INDEXED", "RELATIVE"} & set(clause):
            problems.append(f"file {name}: only sequential files are supported")
        selects[name] = (dd, "line_sequential" if "LINE" in clause else "sequential")
    mode = None
    for i, word in enumerate(words):
        if word == "OPEN" and tokens[i].kind == "word":
            mode = ""
        elif mode is not None:
            if word in ("INPUT", "OUTPUT", "EXTEND", "I-O"):
                mode = word
            elif mode and word in selects:
                opens.setdefault(word, set()).add(mode)
            else:
                mode = None
    return [CobolFile(dd, org, frozenset(opens.get(name, ()))) for name, (dd, org) in selects.items()], problems


def _job_order(graph: WorkflowGraph, problems: list[str]) -> list[str]:
    """Declared order, moved only as far as the dependencies require."""
    ids = [job.id for job in graph.jobs]
    waiting = {i: set() for i in ids}
    for edge in graph.dependencies:
        if edge.before not in waiting or edge.after not in waiting:
            problems.append(f"dependency {edge.before} -> {edge.after} names an unknown job")
        else:
            waiting[edge.after].add(edge.before)
    order: list[str] = []
    while len(order) < len(ids):
        ready = next((i for i in ids if i not in order and waiting[i] <= set(order)), None)
        if ready is None:
            problems.append("job dependencies form a cycle")
            return ids
        order.append(ready)
    return order


def _ancestors(graph: WorkflowGraph) -> dict[str, set]:
    found = {job.id: {e.before for e in graph.dependencies if e.after == job.id} for job in graph.jobs}
    for _ in graph.jobs:
        for job, before in found.items():
            found[job] = before.union(*(found.get(b, set()) for b in before))
    return found


def _check_flow(graph: WorkflowGraph, steps: list[tuple[str, Step]], problems: list[str]) -> None:
    datasets = {d.name: d for d in graph.datasets}
    if len(datasets) != len(graph.datasets):
        problems.append("dataset names are not unique")
    ancestors = _ancestors(graph)
    producers: dict[str, list[str]] = {}
    for job_id, step in steps:
        for binding in step.bindings:
            if binding.dataset is None:
                continue
            dataset = datasets.get(binding.dataset)
            if dataset is None:
                problems.append(f"{step.id} {binding.dd}: dataset {binding.dataset} is not described")
                continue
            earlier = producers.get(binding.dataset, [])
            if binding.mode in _READS or binding.mode == "mod" and earlier:
                if not earlier and not dataset.external and dataset.content is None:
                    problems.append(f"{step.id} {binding.dd}: {binding.dataset} has no earlier producer "
                                    "and is not external")
                for job in earlier:
                    if job != job_id and job not in ancestors[job_id]:
                        problems.append(f"{step.id}: reads {binding.dataset} from job {job} without a "
                                        "dependency on it")
            if binding.mode == "out" and earlier:
                problems.append(f"{step.id} {binding.dd}: {binding.dataset} is created more than once")
            if binding.mode in _WRITES:
                producers.setdefault(binding.dataset, []).append(job_id)


def prepare(graph: WorkflowGraph, files: dict[str, str]) -> PreparedWorkflow:
    """Every check that needs no model, the resolved COBOL sources and the target plan."""
    problems = [f"parser: {item}" for item in graph.unsupported]
    jobs = {job.id: job for job in graph.jobs}
    if len(jobs) != len(graph.jobs):
        problems.append("job ids are not unique")
    step_ids = [s.id for job in graph.jobs for s in job.steps]
    if len(set(step_ids)) != len(step_ids):
        problems.append("step ids are not unique")
    order = _job_order(graph, problems)
    steps = [(job_id, step) for job_id in order for step in jobs[job_id].steps]

    sources: dict[str, ProgramSource] = {}
    assigned: dict[str, tuple[CobolFile, ...]] = {}
    for job_id, step in steps:
        if step.source_path is None or step.source_path not in files:
            problems.append(f"{step.id}: no COBOL source for program {step.program} "
                            "(utilities and load modules are not supported)")
            continue
        known = sources.get(step.program)
        if known is None:
            resolved = resolve_module(files, step.source_path)
            if not resolved["supported"]:
                problems.append(f"{step.program}: unresolved or unsupported source "
                                f"({', '.join(resolved['blocking_codes'])})")
                continue
            found, unsupported = cobol_files(resolved["source"])
            problems += [f"{step.program}: {p}" for p in unsupported]
            sources[step.program] = ProgramSource(
                program=step.program, path=step.source_path, cobol_source=resolved["source"],
                source_map=tuple(resolved["source_map"] or ()), cobol_sha256=source_sha256(resolved["source"]))
            assigned[step.program] = tuple(found)
        elif known.path != step.source_path:
            problems.append(f"{step.program}: two different source files")
    if len(sources) > MAX_PROGRAMS:
        problems.append(f"more than {MAX_PROGRAMS} programs")

    seen: dict[str, str] = {}
    for job_id, step in steps:
        bound = {b.dd: b for b in step.bindings}
        if len(bound) != len(step.bindings):
            problems.append(f"{step.id}: a DD name is bound twice")
        if sum(b.mode == "stdin" for b in step.bindings) > 1:
            problems.append(f"{step.id}: more than one DD feeds ACCEPT")
        if step.run_when is not None:
            for name in step.run_when.references():
                if seen.get(name) != job_id:
                    problems.append(f"{step.id}: condition refers to {name}, not an earlier step of the job")
        seen[step.id] = job_id
        if step.program not in assigned:
            continue
        for file in assigned[step.program]:
            binding = bound.get(file.dd)
            if binding is None or binding.dataset is None:
                problems.append(f"{step.id}: {step.program} assigns DD {file.dd}, which the step does not bind")
                continue
            dataset = next((d for d in graph.datasets if d.name == binding.dataset), None)
            if dataset and binding.mode != "stdin" and dataset.organization != file.organization:
                problems.append(f"{step.id} {file.dd}: the program reads it as {file.organization}, but "
                                f"{dataset.name} is {dataset.organization}")
            writes = file.opens & {"OUTPUT", "EXTEND", "I-O"}
            if (binding.mode == "stdin" or binding.mode == "in" and writes
                    or binding.mode in ("out", "mod") and not writes):
                problems.append(f"{step.id} {file.dd}: bound as {binding.mode}, but the program opens it "
                                f"{', '.join(sorted(file.opens)) or 'never'}")
        unused = sorted(d for d, b in bound.items()
                        if b.mode in _WRITES and d not in {f.dd for f in assigned[step.program]})
        if unused:
            problems.append(f"{step.id}: no file of {step.program} writes DD {', '.join(unused)}")
    _check_flow(graph, steps, problems)
    if problems:
        raise WorkflowRejected(list(dict.fromkeys(problems)))
    plan = WorkflowPlan(
        graph_sha256=canonical_sha256(graph), job_order=tuple(order), dependencies=graph.dependencies,
        datasets=graph.datasets, steps=tuple(PlanStep(step_id=s.id, job_id=j, program=s.program, bindings=s.bindings,
                             run_when=s.run_when, after_abend=s.after_abend) for j, s in steps))
    validate_plan(graph, plan)
    return PreparedWorkflow(graph, plan, tuple(sources.values()), assigned)


def validate_plan(graph: WorkflowGraph, plan: WorkflowPlan) -> None:
    """The plan keeps every step, its order, its datasets and its conditions. Independent of how the
    plan was made, so a changed or repaired plan is checked the same way."""
    problems = []
    if plan.graph_sha256 != canonical_sha256(graph):
        problems.append("plan belongs to a different job graph")
    expected = {s.id: (job.id, s) for job in graph.jobs for s in job.steps}
    planned = [s.step_id for s in plan.steps]
    if sorted(planned) != sorted(expected):
        missing = sorted(set(expected) - set(planned))
        problems.append(f"plan steps differ from the graph (missing: {', '.join(missing) or 'none'})")
    if plan.dependencies != graph.dependencies:
        problems.append("job dependencies changed")
    if plan.datasets != graph.datasets:
        problems.append("dataset definitions changed")
    if (plan.job_order != tuple(dict.fromkeys(s.job_id for s in plan.steps))
            or sorted(plan.job_order) != sorted(job.id for job in graph.jobs)):
        problems.append("job order does not match the steps")
    position = {name: n for n, name in enumerate(planned)}
    for step in plan.steps:
        if step.step_id not in expected:
            continue
        job_id, source = expected[step.step_id]
        if (step.job_id, step.program) != (job_id, source.program):
            problems.append(f"{step.step_id}: job or program changed")
        if step.bindings != source.bindings:
            problems.append(f"{step.step_id}: dataset bindings changed")
        if (step.run_when, step.after_abend) != (source.run_when, source.after_abend):
            problems.append(f"{step.step_id}: execution condition changed")
    jobs = {job.id: [s.id for s in job.steps if s.id in position] for job in graph.jobs}
    for job_id, names in jobs.items():
        if [position[n] for n in names] != sorted(position[n] for n in names):
            problems.append(f"{job_id}: steps are out of order")
    for edge in graph.dependencies:
        before, after = jobs.get(edge.before), jobs.get(edge.after)
        if before and after and max(position[n] for n in before) > min(position[n] for n in after):
            problems.append(f"{edge.after} runs before {edge.before} has finished")
    if problems:
        raise WorkflowRejected(problems)


def workflow_rules(graph: WorkflowGraph, plan: WorkflowPlan) -> tuple[WorkflowRule, ...]:
    """Relationships between steps, read from the graph, each with the JCL lines it comes from."""
    rules, writers = [], {}
    refs = {s.id: s.ref for job in graph.jobs for s in job.steps}
    for step in plan.steps:
        for b in step.bindings:
            for source, written in writers.get(b.dataset, ()) if b.mode in _READS | {"mod"} else ():
                rules.append(WorkflowRule(
                    id=f"handoff:{source}:{step.step_id}:{b.dd}", kind="dataset_handoff",
                    description=f"{step.step_id} reads {b.dataset} ({b.dd}) as written by {source}.",
                    steps=(source, step.step_id), refs=(written.ref, b.ref)))
        for b in step.bindings:
            if b.mode in _WRITES:
                writers.setdefault(b.dataset, []).append((step.step_id, b))
        if step.run_when is not None:
            earlier = sorted(step.run_when.references())
            rules.append(WorkflowRule(
                id=f"condition:{step.step_id}", kind="condition",
                description=f"{step.step_id} runs only when its condition on {', '.join(earlier)} holds.",
                steps=(*earlier, step.step_id), refs=(refs[step.step_id],)))
    last = {s.job_id: s.step_id for s in plan.steps}
    first = {s.job_id: s.step_id for s in reversed(plan.steps)}
    for edge in graph.dependencies:
        rules.append(WorkflowRule(
            id=f"order:{edge.before}:{edge.after}", kind="job_order",
            description=(f"{edge.after} starts after {edge.before}"
                         + ("" if edge.max_return_code is None else
                            f" ends with return code at most {edge.max_return_code}")
                         + f" ({'inferred' if edge.inferred else edge.kind})."),
            steps=(last[edge.before], first[edge.after]), refs=(edge.ref,) if edge.ref else ()))
    return tuple(rules)


INSTRUCTIONS = (
    " This program is one step of a batch job workflow, and this paragraph overrides any statement above "
    "that only stdin and stdout may be used. workflow_context lists the program's files. The runner gives "
    "each file's path in the environment variable DD_<name>, <name> being its ASSIGN (DD) name. Open it as "
    "os.environ.get('DD_<name>', '<name>'), with both strings written out as literals. "
    "line_sequential: one record per line, trailing spaces removed on write. sequential: fixed-length "
    "records with no line breaks. Keep every record layout exactly, because the next step reads these "
    "bytes. End with sys.exit(n) where n is the COBOL RETURN-CODE, which the runner accepts only as 0, 4, "
    "8, 12 or 16; list any other value as unsupported, and let an abnormal end raise. Do not "
    "open files that are not listed, and do not merge the work of other steps into this program. "
    "unsupported_constructs lists only what the Python does NOT reproduce; a construct you reproduced, "
    "including a COBOL intrinsic function written in Python, is not listed there but, if in doubt, in "
    "uncertainties.")


def _context(prepared: PreparedWorkflow, program: str) -> dict:
    datasets = {d.name: d for d in prepared.graph.datasets}
    uses = []
    for step in prepared.plan.steps:
        if step.program == program:
            uses.append({"step": step.step_id, "files": [
                {"dd": b.dd, "mode": b.mode, "dataset": b.dataset,
                 "record_length": datasets[b.dataset].record_length if b.dataset in datasets else None,
                 "shared_with_programs": sorted({o.program for o in prepared.plan.steps if o.program != program
                                                 and any(x.dataset == b.dataset for x in o.bindings)})}
                for b in step.bindings if b.mode != "sysout"]})
    return {"program": program, "cobol_files": [{"dd": f.dd, "organization": f.organization}
                                                for f in prepared.files[program]], "steps": uses}


def _strings(python_source: str) -> set[str]:
    parsed = bundle.parse(python_source)
    texts = parsed[1].values() if parsed else [python_source]
    return {node.value for text in texts for node in ast.walk(ast.parse(text))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)}


def translate_workflow(prepared: PreparedWorkflow, *, gemini: GeminiGateway,
                       budget_factory: Callable[[], Budget] = Budget,
                       cache: MutableMapping[str, Modernization] | None = None) -> WorkflowCandidate:
    """One translation per program, however many steps run it. Each program gets its own budget, and a
    cached translation is used only for identical source, context, prompt version and model."""
    model = str(getattr(gemini, "model", ""))
    modules, uncertainties = [], []
    for program in prepared.programs:
        context = _context(prepared, program.program)
        key = canonical_sha256([program.cobol_sha256, context, PROMPT_VERSION, INSTRUCTIONS, model])
        result = cache.get(key) if cache is not None else None
        reused = result is not None
        if result is None:
            result = modernize(program.cobol_source, GenericProtocol(), [], gemini=gemini,
                               budget=budget_factory(), extra_instructions=INSTRUCTIONS,
                               extra_data={"workflow_context": context})
        if result.unsupported_constructs:
            raise WorkflowRejected([f"{program.program}: the translation reports unsupported "
                                    f"{item.construct}" for item in result.unsupported_constructs])
        literals = _strings(result.candidate)
        unnamed = sorted(f.dd for f in prepared.files[program.program] if f"DD_{f.dd}" not in literals)
        if unnamed:
            raise IntelligenceError("candidate_datasets",
                                    f"{program.program}: the Python does not use DD_ variables for {', '.join(unnamed)}.")
        if cache is not None:
            cache[key] = result
        rules, refs = [], {}
        for rule in result.rules:
            named = rule.model_copy(update={"id": f"{program.program}:{rule.id}"})
            rules.append(named)
            refs[named.id] = tuple(SourceRef.model_validate(r) for r in
                                   source_refs(list(program.source_map), list(rule.cobol_lines)))
        uncertainties += [f"{program.program}: {u}" for u in result.uncertainties]
        modules.append(ProgramModule(
            program=program.program, python_source=result.candidate, explanation=result.explanation,
            rules=tuple(rules), rule_refs=refs, uncertainties=result.uncertainties,
            cobol_sha256=program.cobol_sha256, python_sha256=source_sha256(result.candidate),
            translation_key=key, reused=reused, requested_model=model))
    uncertainties += [f"Job order {e.before} -> {e.after} is inferred; confirm it."
                      for e in prepared.graph.dependencies if e.inferred]
    return WorkflowCandidate(
        plan=prepared.plan, programs=prepared.programs, modules=tuple(modules),
        workflow_rules=workflow_rules(prepared.graph, prepared.plan), uncertainties=tuple(uncertainties),
        candidate_sha256=WorkflowCandidate.revision(prepared.plan, modules))
